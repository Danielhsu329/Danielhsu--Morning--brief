# -*- coding: utf-8 -*-
"""
Generates index.html and archive/<YYYYMMDD>.html for the Buy-Side 3-Minute 4-Block Tactical Brief (v2.0),
preserving ARES_NAV navigation, weekly House View dual-track link, and seamless backward compatibility
for historical v1 JSON editions.
"""
import json
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-Hant" class="dark scroll-smooth">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>全球宏觀與產業策略晨報｜__DATE__｜買方 3 分鐘戰術決策簡報 (v2.2)</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600;700&family=Noto+Sans+TC:wght@400;500;700;800&display=swap" rel="stylesheet" />
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          fontFamily: {
            sans: ['Inter', 'Noto Sans TC', 'system-ui', 'sans-serif'],
            mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'monospace']
          }
        }
      }
    };
  </script>
  <style>
    body {
      background-color: #090e1a;
      color: #e2e8f0;
      font-family: 'Inter', 'Noto Sans TC', system-ui, sans-serif;
    }
    .font-mono-num {
      font-family: 'JetBrains Mono', ui-monospace, SFMono-Regular, monospace;
      font-variant-numeric: tabular-nums;
    }
    ::-webkit-scrollbar { width: 7px; height: 7px; }
    ::-webkit-scrollbar-track { background: #090e1a; }
    ::-webkit-scrollbar-thumb { background: #334155; border-radius: 9999px; }
    ::-webkit-scrollbar-thumb:hover { background: #475569; }
    details > summary { list-style: none; }
    details > summary::-webkit-details-marker { display: none; }
    /* Card A: Foreign Real Intent Matrix (.fi-* isolated namespace) */
    .fi-card {
      --fi-bg: #090e1a;
      --fi-tile-bg: #111827;
      --fi-border: rgba(148, 163, 184, 0.18);
      --fi-text: #f1f5f9;
      --fi-muted: #94a3b8;
      --fi-green: #10b981;
      --fi-amber: #f59e0b;
      --fi-red: #ef4444;
      background: var(--fi-bg);
      border: 1px solid var(--fi-border);
      border-radius: 12px;
      padding: 16px 18px;
      color: var(--fi-text);
    }
    .fi-header { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
    .fi-title { margin: 0; font-size: 14px; font-weight: 800; letter-spacing: 0.02em; }
    .fi-badge { display: inline-flex; align-items: center; gap: 6px; padding: 4px 11px; border-radius: 999px; font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums; }
    .fi-badge.is-green { background: rgba(16, 185, 129, 0.14); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.35); }
    .fi-badge.is-amber { background: rgba(245, 158, 11, 0.14); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.35); }
    .fi-badge.is-red   { background: rgba(239, 68, 68, 0.14);  color: #f87171; border: 1px solid rgba(239, 68, 68, 0.35); }
    .fi-spectrum { margin-bottom: 15px; }
    .fi-track { position: relative; height: 8px; border-radius: 999px; background: linear-gradient(90deg, var(--fi-green) 0%, var(--fi-amber) 50%, var(--fi-red) 100%); opacity: 0.9; }
    .fi-marker { position: absolute; top: 50%; left: var(--pos, 50%); transform: translate(-50%, -50%); width: 16px; height: 16px; border-radius: 50%; background: #ffffff; border: 3px solid #090e1a; box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.5), 0 2px 6px rgba(0, 0, 0, 0.6); }
    .fi-scale { display: flex; justify-content: space-between; margin-top: 7px; font-size: 11px; color: var(--fi-muted); }
    .fi-scale .is-active { color: var(--fi-text); font-weight: 700; }
    .fi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
    .fi-tile { background: var(--fi-tile-bg); border: 1px solid var(--fi-border); border-top: 3px solid var(--tile-accent, var(--fi-muted)); border-radius: 8px; padding: 11px 12px; display: flex; flex-direction: column; gap: 4px; }
    .fi-tile.is-green { --tile-accent: var(--fi-green); --verdict-color: #34d399; }
    .fi-tile.is-amber { --tile-accent: var(--fi-amber); --verdict-color: #fbbf24; }
    .fi-tile.is-red   { --tile-accent: var(--fi-red);   --verdict-color: #f87171; }
    .fi-q { font-size: 11px; color: var(--fi-muted); }
    .fi-q-row { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
    .fi-rebal-tag { font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 4px; background: rgba(56, 189, 248, 0.14); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.35); white-space: nowrap; }
    .fi-verdict { display: flex; align-items: center; gap: 7px; font-size: 16px; font-weight: 800; color: var(--verdict-color, var(--fi-text)); line-height: 1.25; }
    .fi-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--tile-accent); box-shadow: 0 0 8px var(--tile-accent); flex-shrink: 0; }
    .fi-meta { font-size: 11px; color: #cbd5e1; font-variant-numeric: tabular-nums; line-height: 1.35; }
    @media (max-width: 768px) { .fi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    /* Block 03 three-tier allocation card (.b3-tier-*) */
    .b3-tier-card { --t-bg:#090e1a; --t-tile-bg:#111827; --t-border:rgba(148,163,184,0.18); --t-text:#f1f5f9; --t-muted:#94a3b8; --t-green:#10b981; --t-sky:#38bdf8; --t-amber:#f59e0b; --t-red:#ef4444; background:var(--t-bg); border:1px solid var(--t-border); border-radius:12px; padding:16px 18px; color:var(--t-text); }
    .b3-tier-head { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:12px; }
    .b3-tier-title { margin:0; font-size:14px; font-weight:800; }
    .b3-tier-summary { display:inline-flex; align-items:center; gap:7px; padding:4px 12px; border-radius:999px; font-size:12px; font-weight:700; }
    .b3-tier-summary.is-sky { background:rgba(56,189,248,.14); color:#7dd3fc; border:1px solid rgba(56,189,248,.35); }
    .b3-tier-summary.is-amber { background:rgba(245,158,11,.14); color:#fbbf24; border:1px solid rgba(245,158,11,.35); }
    .b3-tier-summary.is-green { background:rgba(16,185,129,.14); color:#34d399; border:1px solid rgba(16,185,129,.35); }
    .b3-tier-summary.is-red { background:rgba(239,68,68,.16); color:#f87171; border:1px solid rgba(239,68,68,.45); }
    .b3-hedge-alert { display:none; margin-bottom:12px; padding:10px 14px; border-radius:8px; background:rgba(239,68,68,.14); border:1px solid rgba(239,68,68,.45); color:#fca5a5; font-size:12.5px; font-weight:700; }
    .b3-tier-card.is-hedge .b3-hedge-alert { display:block; }
    .b3-tier-card.is-hedge .b3-tier-steps { opacity:.45; filter:grayscale(.4); }
    .b3-tier-steps { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin-bottom:12px; }
    .b3-step { background:var(--t-tile-bg); border:1px solid var(--t-border); border-top:3px solid rgba(148,163,184,.28); border-radius:9px; padding:11px 13px; display:flex; flex-direction:column; gap:6px; }
    .b3-step.is-unlocked { border-top-color:var(--t-green); }
    .b3-step.is-current { border-color:rgba(56,189,248,.42); border-top-color:var(--step-accent,var(--t-sky)); background:linear-gradient(180deg,rgba(56,189,248,.08) 0%,var(--t-tile-bg) 100%); }
    .b3-step.is-current.tone-amber { --step-accent:var(--t-amber); border-color:rgba(245,158,11,.45); background:linear-gradient(180deg,rgba(245,158,11,.09) 0%,var(--t-tile-bg) 100%); }
    .b3-step.is-current.tone-green { --step-accent:var(--t-green); border-color:rgba(16,185,129,.45); background:linear-gradient(180deg,rgba(16,185,129,.09) 0%,var(--t-tile-bg) 100%); }
    .b3-step.is-locked { opacity:.6; }
    .b3-step-top { display:flex; justify-content:space-between; align-items:center; gap:6px; }
    .b3-step-label { font-size:11px; font-weight:700; color:var(--t-muted); }
    .b3-step-pill { font-size:10.5px; font-weight:700; padding:2px 7px; border-radius:999px; background:rgba(148,163,184,.14); color:#94a3b8; }
    .b3-step.is-current .b3-step-pill { background:rgba(56,189,248,.18); color:#7dd3fc; }
    .b3-step.tone-amber .b3-step-pill { background:rgba(245,158,11,.18); color:#fbbf24; }
    .b3-step.tone-green .b3-step-pill { background:rgba(16,185,129,.18); color:#34d399; }
    .b3-step.is-unlocked .b3-step-pill { background:rgba(16,185,129,.14); color:#34d399; }
    .b3-step-name { font-size:15px; font-weight:800; display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
    .b3-cap { font-size:12px; font-weight:700; color:#cbd5e1; }
    .b3-step-desc { margin:0; font-size:11.5px; color:#cbd5e1; line-height:1.45; }
    .b3-step-cond { font-size:11px; color:var(--t-muted); border-top:1px dashed rgba(148,163,184,.18); padding-top:6px; margin-top:auto; }
    .b3-gates-bar { display:flex; flex-wrap:wrap; align-items:center; gap:8px; padding-top:10px; border-top:1px solid var(--t-border); font-size:11.5px; }
    .b3-gates-title { color:var(--t-muted); font-weight:700; }
    .b3-gate-chip { display:inline-flex; align-items:center; gap:6px; padding:3px 9px; border-radius:6px; border:1px solid var(--t-border); background:rgba(15,23,42,.65); color:#cbd5e1; }
    .b3-gate-chip.is-pass { border-color:rgba(16,185,129,.35); background:rgba(16,185,129,.10); color:#a7f3d0; }
    .b3-gate-chip.is-fail { border-color:rgba(245,158,11,.32); background:rgba(245,158,11,.08); color:#fde68a; }
    .b3-dot { width:7px; height:7px; border-radius:50%; flex-shrink:0; }
    .is-pass .b3-dot { background:var(--t-green); box-shadow:0 0 6px var(--t-green); }
    .is-fail .b3-dot { background:var(--t-amber); }
    @media (max-width: 768px) { .b3-tier-steps { grid-template-columns:1fr; } }
    /* Block 04 dual-track status */
    .pair-status-bar { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
    .pair-metrics { display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); gap:12px; border:1px solid #1e293b; background:#111827; border-radius:8px; padding:8px 12px; font-family:'JetBrains Mono', ui-monospace, monospace; font-variant-numeric:tabular-nums; }
    .pair-metrics > div { display:flex; flex-direction:column; gap:3px; min-width:0; }
    .pair-metrics span { font-size:10px; color:#64748b; }
    .pair-metrics strong { font-size:12px; white-space:nowrap; }
    @media (max-width: 640px) { .pair-metrics { grid-template-columns:repeat(2, minmax(0,1fr)); } }
    .pairs-chart-card { align-self: start; position: sticky; top: 84px; }
    .pair-badge { font-size:11.5px; font-weight:700; padding:3px 10px; border-radius:999px; border:1px solid transparent; }
    .pair-badge.is-green { background:rgba(16,185,129,.14); color:#34d399; border-color:rgba(16,185,129,.35); }
    .pair-badge.is-amber { background:rgba(245,158,11,.14); color:#fbbf24; border-color:rgba(245,158,11,.35); }
    .pair-badge.is-red { background:rgba(239,68,68,.14); color:#f87171; border-color:rgba(239,68,68,.4); }
    .pair-badge.is-muted { background:rgba(148,163,184,.12); color:#cbd5e1; border-color:rgba(148,163,184,.25); }
    .pair-lock-sub { font-size:11.5px; color:#94a3b8; background:rgba(148,163,184,.1); border:1px solid rgba(148,163,184,.22); padding:3px 9px; border-radius:999px; }
    @media print { .z-filter-btn { display:none; } /* z-cards hidden by JS filter stay hidden in PDF for a compact first page; remove this note to print all */ }
  </style>
</head>
<body class="min-h-screen bg-[#090e1a] text-slate-200 antialiased selection:bg-[#38bdf8]/30 selection:text-white">
<!-- ARES_NAV_START -->
<style>
  #ares-brief-nav {
    position: sticky;
    top: 0;
    z-index: 99999;
    width: 100%;
    box-sizing: border-box;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding: 8px 20px;
    background: rgba(15, 23, 42, 0.96);
    backdrop-filter: blur(8px);
    color: #f1f5f9;
    border-bottom: 1px solid #334155;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft JhengHei", sans-serif;
    font-size: 13px;
    line-height: 1.4;
  }
  #ares-brief-nav .ares-nav-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  #ares-brief-nav .ares-nav-badge {
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.5px;
    background: __BADGE_BG__;
    color: __BADGE_FG__;
  }
  #ares-brief-nav .ares-nav-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  #ares-brief-nav .ares-nav-btn {
    display: inline-block;
    padding: 4px 12px;
    border-radius: 5px;
    text-decoration: none;
    font-size: 12px;
    font-weight: 600;
    transition: background 0.15s ease;
  }
  #ares-brief-nav .ares-nav-primary { background: #2563eb; color: #ffffff; }
  #ares-brief-nav .ares-nav-primary:hover { background: #1d4ed8; }
  #ares-brief-nav .ares-nav-secondary { background: #1e293b; color: #cbd5e1; border: 1px solid #475569; }
  #ares-brief-nav .ares-nav-secondary:hover { background: #334155; color: #ffffff; }
  #ares-brief-nav .ares-nav-weekly { background: #115e59; color: #99f6e4; border: 1px solid #0d9488; }
  #ares-brief-nav .ares-nav-weekly:hover { background: #0f766e; color: #ffffff; }
  #ares-brief-nav + header { top: var(--brief-nav-height, 45px); }
  [id^="sec-"] { scroll-margin-top: calc(var(--brief-sticky-height, 160px) + 12px); }
  @media screen and (max-width: 1023px) {
    #ares-brief-nav + header { position: static; }
  }
  @media print { #ares-brief-nav { display: none !important; } }
</style>
<div id="ares-brief-nav">
  <div class="ares-nav-left">
    <span class="ares-nav-badge">__NAV_BADGE__</span>
    <span>__NAV_STATUS__</span>
  </div>
  <div class="ares-nav-actions">
    __NAV_ACTIONS__
  </div>
</div>
<!-- ARES_NAV_END -->

  <!-- ==================== STICKY TACTICAL COMMAND BAR ==================== -->
  <header class="sticky top-[41px] z-40 border-b border-[#1e293b] bg-[#090e1a]/95 backdrop-blur-md shadow-lg shadow-black/40">
    <div class="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
      <div class="flex flex-col gap-2.5 py-2.5 lg:flex-row lg:items-center lg:justify-between">
        <div class="flex flex-wrap items-center gap-2.5">
          <div class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[#38bdf8] to-blue-600 text-xs font-extrabold text-slate-950">
            PM
          </div>
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <h1 class="text-sm sm:text-base font-extrabold tracking-tight text-white">買方跨資產戰術晨報</h1>
              <span id="headerDateBadge" class="rounded border border-[#38bdf8]/40 bg-[#38bdf8]/15 px-2 py-0.5 font-mono-num text-[11px] font-bold text-[#38bdf8]">__DATE__</span>
              <span id="qaConfidence" role="status" class="rounded border px-2 py-0.5 font-mono-num text-[10px] font-bold" style="color:__QA_COLOR__">__QA_TEXT__</span>
              <span id="anchorBadge" role="status" class="text-[11px] font-bold text-amber-300">__ANCHOR_STATUS__</span>
            </div>
            <p class="text-[11px] font-mono-num text-slate-400">
              截止：<span id="headerCutoff" class="text-slate-200">__CUTOFF__</span>
              <span class="mx-1.5 text-slate-600">|</span>
              美股 <span id="metaUsDate" class="text-slate-200">__US_DATE__</span> · 台股 <span id="metaTwDate" class="text-slate-200">__TW_DATE__</span> · 夜盤歸屬 <span id="metaNightDate" class="text-[#38bdf8]">__NIGHT_DATE__</span>
            </p>
          </div>
          <span id="syncBadge" class="inline-flex items-center gap-1.5 rounded-full border border-[#f59e0b]/40 bg-[#f59e0b]/15 px-2.5 py-0.5 text-[10px] font-bold text-[#f59e0b]">
            <span class="h-1.5 w-1.5 rounded-full bg-[#f59e0b]"></span>Built-in __DATE__
          </span>
        </div>

        <!-- Controls -->
        <div class="flex flex-wrap items-center gap-2">
          <div class="inline-flex items-center rounded-lg border border-[#334155] bg-[#111827] p-0.5">
            <button id="btnPrevDate" type="button" title="較早一期" class="rounded px-2 py-1 text-xs font-bold text-slate-300 hover:bg-[#1e293b] hover:text-white disabled:opacity-35 transition">‹</button>
            <select id="dateSelect" aria-label="歷史日期切換" class="bg-transparent px-2 py-1 text-xs font-mono-num font-semibold text-slate-100 focus:outline-none cursor-pointer">
              <option value="__DATE__" class="bg-[#111827]">__DATE__ (最新 v2)</option>
            </select>
            <button id="btnNextDate" type="button" title="較新一期" class="rounded px-2 py-1 text-xs font-bold text-slate-300 hover:bg-[#1e293b] hover:text-white disabled:opacity-35 transition">›</button>
          </div>
          <button id="btnRefreshData" type="button" class="inline-flex items-center gap-1 rounded-lg border border-[#334155] bg-[#111827] px-2.5 py-1.5 text-xs font-semibold text-slate-200 hover:border-[#38bdf8] hover:text-[#38bdf8] transition">
            <span id="refreshIcon" class="inline-block">↻</span><span class="hidden sm:inline">同步</span>
          </button>
          <button id="btnOpenJsonModal" type="button" class="inline-flex items-center gap-1 rounded-lg border border-[#38bdf8]/40 bg-[#38bdf8]/10 px-2.5 py-1.5 text-xs font-bold text-[#38bdf8] hover:bg-[#38bdf8]/20 transition">
            <span class="font-mono-num">{ }</span><span>JSON</span>
          </button>
        </div>
      </div>

      <!-- 3-Minute Section Jump Bar -->
      <nav class="flex items-center gap-1.5 overflow-x-auto pb-2 text-xs font-semibold text-slate-400">
        <a href="#sec-decision" class="whitespace-nowrap rounded-md bg-[#1e293b]/80 px-2.5 py-1 text-white hover:bg-[#38bdf8]/20 hover:text-[#38bdf8] transition">決策指令 & Variant</a>
        <a href="#sec-block1" class="whitespace-nowrap rounded-md px-2.5 py-1 hover:bg-[#1e293b] hover:text-white transition">① 隔夜異常 & Z-Score</a>
        <a href="#sec-block2" class="whitespace-nowrap rounded-md px-2.5 py-1 hover:bg-[#1e293b] hover:text-white transition">② 波動率與跨資產溫度計</a>
        <a href="#sec-block3" class="whitespace-nowrap rounded-md px-2.5 py-1 hover:bg-[#1e293b] hover:text-white transition">③ 事件 Payoff 矩陣 & 機械觸發線</a>
        <a href="#sec-block4" class="whitespace-nowrap rounded-md px-2.5 py-1 hover:bg-[#1e293b] hover:text-white transition">④ 核心配對交易 (Pairs)</a>
        <a href="#sec-appendix" class="whitespace-nowrap rounded-md px-2.5 py-1 text-slate-500 hover:bg-[#1e293b] hover:text-slate-200 transition">附表：25 跨資產／台股原始明細</a>
      </nav>
    </div>
  </header>

  <script>
    // Wrapped labels and the archive links change the height of the sticky bars.
    (() => {
      const nav = document.getElementById('ares-brief-nav');
      const header = nav.nextElementSibling;
      const updateOffsets = () => {
        const style = document.documentElement.style;
        const navHeight = nav.offsetHeight;
        const headerHeight = getComputedStyle(header).position === 'sticky' ? header.offsetHeight : 0;
        style.setProperty('--brief-nav-height', navHeight + 'px');
        style.setProperty('--brief-sticky-height', (navHeight + headerHeight) + 'px');
      };
      updateOffsets();
      if ('ResizeObserver' in window) {
        const bars = new ResizeObserver(updateOffsets);
        bars.observe(nav);
        bars.observe(header);
      }
      window.addEventListener('resize', updateOffsets);
    })();
  </script>
  <!-- Toast -->
  <div id="toastBanner" class="hidden fixed bottom-5 right-5 z-50 max-w-sm rounded-xl border border-[#334155] bg-[#111827]/95 px-4 py-3 text-xs font-medium text-slate-100 shadow-2xl backdrop-blur-md">
    <div class="flex items-center gap-2.5">
      <span id="toastDot" class="h-2 w-2 shrink-0 rounded-full bg-[#38bdf8]"></span>
      <span id="toastText">已載入資料</span>
    </div>
  </div>

  <!-- ==================== MAIN 4-BLOCK TACTICAL WORKSPACE ==================== -->
  <main class="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8 py-5 space-y-6">

    <!-- Legacy v1 Compatibility Banner (Hidden on v2 Editions) -->
    <div id="legacyV1Banner" class="hidden rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div class="text-xs text-amber-100 space-y-0.5">
        <div class="font-extrabold text-amber-300">歷史存檔相容模式（Schema v1 六模組版）</div>
        <p>您目前選取的是改版前之六模組完整日報 JSON；下方已自動轉換顯示核心摘要與附表，亦可直接開啟當日原始封存快照。</p>
      </div>
      <a id="legacyArchiveLink" href="archive/" class="shrink-0 rounded-lg bg-amber-500 px-3.5 py-2 text-xs font-extrabold text-slate-950 hover:bg-amber-400 transition">
        開啟當日完整六模組快照 →
      </a>
    </div>

    <!-- ==================== DECISION HEADER: ACTION DELTA & VARIANT PERCEPTION ==================== -->
    <section id="sec-decision" class="space-y-4">
      <div class="rounded-2xl border border-[#334155] bg-gradient-to-br from-[#111827] via-[#0f172a] to-[#1e293b]/70 p-5 shadow-xl space-y-4">
        <!-- Action Delta Command Strip -->
        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-[#1e293b] pb-4">
          <div class="space-y-1.5">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-[10px] font-mono-num font-bold uppercase tracking-widest text-slate-400">TODAY'S ACTION DELTA // 開盤決策指令</span>
              <span id="actionCodeBadge" class="rounded-md border px-2.5 py-0.5 font-mono-num text-xs font-extrabold">NO ACTION</span>
              <span id="regimePill" class="hidden rounded-md border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[11px] font-bold text-amber-200"></span>
              <span id="eventPill" class="hidden rounded-md border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 text-[11px] font-bold text-sky-200"></span>
            </div>
            <h2 id="actionDeltaText" class="text-base sm:text-lg font-extrabold text-white leading-snug"></h2>
            <p id="positionPostureText" class="text-xs text-slate-300 leading-relaxed"></p>
          </div>
          <div class="shrink-0 rounded-xl border border-teal-500/30 bg-teal-950/30 px-3.5 py-2.5 text-xs max-w-xs">
            <div class="font-bold text-teal-300">雙軌分工・慢變數已移至週報</div>
            <p class="text-[11px] text-slate-300 mt-0.5 leading-snug">雲端巨頭 FCF/SBC、供應鏈 DSO/DIO、PJM 電力與 FMS 模擬器均收納於週六策略週報。</p>
            <a id="weeklyTrackLink" href="__WEEKLY_HREF__" class="mt-1.5 inline-block text-[11px] font-extrabold text-teal-300 hover:text-white underline">查閱最新深度週報 →</a>
          </div>
        </div>

        <!-- 30-Second Overnight Synthesis -->
        <div class="rounded-xl border border-[#1e293b] bg-[#090e1a]/80 px-4 py-3">
          <span class="text-[10px] font-mono-num font-bold uppercase tracking-wider text-[#38bdf8]">30-SECOND OVERNIGHT SYNTHESIS // 隔夜定價主軸</span>
          <p id="headline30sText" class="mt-1 text-xs sm:text-sm font-semibold text-slate-100 leading-relaxed"></p>
        </div>

        <!-- Consensus vs Variant Perception (Edge) -->
        <div id="variantGrid" class="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div class="rounded-xl border border-[#334155] bg-[#090e1a]/90 p-4 space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
              <span class="text-[11px] font-mono-num font-extrabold uppercase tracking-wider text-slate-400">MARKET CONSENSUS // 市場已定價共識</span>
              <span id="vpTopicLabel" class="text-[11px] leading-relaxed text-slate-400 min-w-0 break-words"></span>
            </div>
            <p id="vpConsensusText" class="text-xs text-slate-300 leading-relaxed"></p>
          </div>
          <div class="rounded-xl border border-[#38bdf8]/50 bg-[#38bdf8]/10 p-4 space-y-2">
            <div class="flex items-center justify-between">
              <span class="text-[11px] font-mono-num font-extrabold uppercase tracking-wider text-[#38bdf8]">VARIANT PERCEPTION (EDGE) // 本報非共識定價差</span>
              <span class="rounded bg-[#38bdf8]/20 px-2 py-0.5 text-[10px] font-mono-num font-bold text-[#38bdf8]">ALPHA EDGE</span>
            </div>
            <p id="vpEdgeText" class="text-xs text-slate-100 font-medium leading-relaxed"></p>
          </div>
        </div>

        <!-- Event-Triggered Fundamental Delta (Only shows on earnings / monthly rev release day!) -->
        <div id="eventDeltaBox" class="hidden rounded-xl border border-amber-500/40 bg-gradient-to-r from-amber-950/30 via-[#111827] to-[#111827] p-4 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <span id="eventDeltaBadge" class="rounded bg-amber-500/20 border border-amber-500/40 px-2 py-0.5 font-mono-num text-[10px] font-extrabold text-amber-300">EVENT DELTA</span>
              <h3 id="eventDeltaTitle" class="text-xs sm:text-sm font-extrabold text-white"></h3>
            </div>
            <span class="text-[10px] text-slate-400">事件觸發自動彈出・平時隱藏免除警報疲勞</span>
          </div>
          <div id="eventDeltaMetrics" class="grid grid-cols-2 lg:grid-cols-4 gap-2.5"></div>
          <p id="eventDeltaImplication" class="text-xs text-amber-100/90 leading-relaxed border-t border-amber-500/20 pt-2"></p>
        </div>
      </div>
    </section>

    <!-- ==================== BLOCK 1: OVERNIGHT ANOMALIES & Z-SCORE ALERTS ==================== -->
    <section id="sec-block1" class="rounded-2xl border border-[#1e293b] bg-[#111827] p-5 shadow-lg space-y-4">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#1e293b] pb-3.5">
        <div>
          <div class="flex items-center gap-2">
            <span class="rounded bg-rose-500/15 border border-rose-500/30 px-2 py-0.5 font-mono-num text-[10px] font-extrabold text-rose-400">BLOCK 01</span>
            <h2 class="text-base font-extrabold text-white">隔夜異常與標準化 Z-Score 亮燈清單</h2>
          </div>
          <p id="b1Summary" class="text-xs text-slate-400 mt-1"></p>
        </div>
        <div class="flex flex-wrap gap-1.5 text-xs">
          <button type="button" data-zfilter="extreme" class="z-filter-btn rounded-lg border border-[#38bdf8] bg-[#38bdf8]/15 px-3 py-1 font-bold text-[#38bdf8]">|Z| &ge; 1.5&sigma; 極端亮燈</button>
          <button type="button" data-zfilter="all" class="z-filter-btn rounded-lg border border-[#334155] bg-[#090e1a] px-3 py-1 font-semibold text-slate-300 hover:text-white">全部訊號</button>
          <button type="button" data-zfilter="tw" class="z-filter-btn rounded-lg border border-[#334155] bg-[#090e1a] px-3 py-1 font-semibold text-slate-300 hover:text-white">台股微結構／套利</button>
        </div>
      </div>

      <!-- v2.2 Macro Desk: 4-Capsule Liquidity Plumbing Strip -->
      <div id="b1LiquidityStrip" class="hidden grid grid-cols-2 lg:grid-cols-4 gap-2.5"></div>

      <div id="b1AlertsGrid" class="grid grid-cols-1 md:grid-cols-2 gap-3.5"></div>
    </section>

    <!-- ==================== BLOCK 2: VOLATILITY & CROSS-ASSET THERMOMETER ==================== -->
    <section id="sec-block2" class="rounded-2xl border border-[#1e293b] bg-[#111827] p-5 shadow-lg space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-[#1e293b] pb-3.5">
        <div class="flex items-center gap-2">
          <span class="rounded bg-[#38bdf8]/15 border border-[#38bdf8]/30 px-2 py-0.5 font-mono-num text-[10px] font-extrabold text-[#38bdf8]">BLOCK 02</span>
          <h2 class="text-base font-extrabold text-white">外資意圖矩陣、機械賣壓雷達與跨資產溫度計</h2>
        </div>
        <span class="text-[11px] font-mono-num text-slate-400">名目避險比 · 借券餘額 · 亞太資金池 · RV20／Gamma · 波動率與信用脈衝</span>
      </div>

      <!-- v2.2 Slimmed Block 02: 3 Primary Cards (Card A Hero + Bottom 2-Col: Card B & VIX Term) + 1 Collapsible Drawer -->
      <div id="b2CardAHero" class="hidden"></div>
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
        <div id="b2CardBHost" class="hidden"></div>
        <div id="b2VixCardHost"></div>
      </div>
      <details id="b2AdvancedDrawer" class="group rounded-xl border border-[#1e293b] bg-[#090e1a]/75 overflow-hidden">
        <summary class="flex cursor-pointer items-center justify-between px-4 py-2.5 text-xs font-bold text-slate-300 hover:bg-[#1e293b]/50 transition">
          <span>▸ 展開進階跨資產明細（動態實質利差、股債相關、市場內部廣度）</span>
          <span class="font-mono-num text-[#38bdf8] group-open:rotate-180 transition-transform">▼</span>
        </summary>
        <div id="b2GaugesGrid" class="border-t border-[#1e293b] p-3.5 grid grid-cols-1 md:grid-cols-2 gap-3"></div>
      </details>
    </section>

    <!-- ==================== BLOCK 3: EVENT PAYOFF MATRIX & HARD MECHANICAL TRIGGERS ==================== -->
    <section id="sec-block3" class="rounded-2xl border border-[#1e293b] bg-[#111827] p-5 shadow-lg space-y-5">
      <div class="border-b border-[#1e293b] pb-3.5 space-y-1">
        <div class="flex items-center justify-between flex-wrap gap-2">
          <div class="flex items-center gap-2">
            <span class="rounded bg-amber-500/15 border border-amber-500/30 px-2 py-0.5 font-mono-num text-[10px] font-extrabold text-amber-400">BLOCK 03</span>
            <h2 class="text-base font-extrabold text-white">今日關鍵事件不對稱損益矩陣 &amp; 機械化觸發線</h2>
          </div>
          <span class="text-[11px] font-mono-num text-emerald-400">機率總和 = 100%｜研究與盤中執行分離</span>
        </div>
        <p id="b3EventBanner" class="text-xs font-semibold text-amber-200/90"></p>
      </div>

      <!-- 3-Scenario Pre-Committed Payoff Matrix -->
      <div id="b3PayoffGrid" class="grid grid-cols-1 lg:grid-cols-3 gap-3.5"></div>

      <div id="b3TierHost"></div>

      <!-- Hard Mechanical Triggers (Add Risk vs Force Hedge/Stop) -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4 pt-1">
        <!-- Add Risk Gates -->
        <div class="rounded-xl border border-emerald-500/30 bg-[#090e1a]/90 p-4 space-y-3">
          <div class="flex items-center justify-between">
            <h3 class="text-xs font-extrabold uppercase tracking-wider text-emerald-400">🟢 結構層加碼綠燈 (Regime Add-Risk Gates)</h3>
            <span class="text-[10px] font-mono-num text-slate-400">決定大倉位・須全過才拉高部位</span>
          </div>
          <div id="b3AddGatesList" class="space-y-2.5"></div>
        </div>

        <!-- Stop / Force Hedge Gates -->
        <div class="rounded-xl border border-rose-500/30 bg-[#090e1a]/90 p-4 space-y-3">
          <div class="flex items-center justify-between">
            <h3 class="text-xs font-extrabold uppercase tracking-wider text-rose-400">🔴 事件／停損避險紅線 (Event &amp; Hard Stop Gates)</h3>
            <span class="text-[10px] font-mono-num text-slate-400">影響短線節奏・觸價即按紀律執行</span>
          </div>
          <div id="b3StopGatesList" class="space-y-2.5"></div>
        </div>
      </div>
    </section>

    <!-- ==================== BLOCK 4: CORE RELATIVE VALUE / PAIR TRADES ==================== -->
    <section id="sec-block4" class="rounded-2xl border border-[#1e293b] bg-[#111827] p-5 shadow-lg space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-[#1e293b] pb-3.5">
        <div class="flex items-center gap-2">
          <span class="rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 font-mono-num text-[10px] font-extrabold text-emerald-400">BLOCK 04</span>
          <h2 class="text-base font-extrabold text-white">核心相對強弱配對追蹤（Relative Value Pairs）</h2>
        </div>
        <span class="text-[11px] font-mono-num text-slate-400">剝離大盤 Beta・聚焦現金流轉換與營運資金閉環分化</span>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        <div id="b4PairsCards" class="lg:col-span-7 space-y-3.5"></div>
        <div class="pairs-chart-card lg:col-span-5 rounded-xl border border-[#1e293b] bg-[#090e1a] p-4 space-y-2.5">
          <div class="flex items-center justify-between mb-2">
            <h3 class="text-xs font-extrabold text-slate-200">近 20 交易日相對強弱比值走勢（Base = 100）</h3>
            <span class="text-[10px] font-mono-num text-slate-400">實盤日收序列</span>
          </div>
          <div class="relative w-full" style="height:256px;min-height:256px;">
            <canvas id="pairsSparkChart"></canvas>
          </div>
          <p class="text-[11px] text-slate-500 mt-2">註：以近 20 日起點標準化為 100，向上代表多方腿（高現金轉換賣鏟／短 DSO 散熱）跑贏空方腿。</p>
        </div>
      </div>
    </section>

    <!-- ==================== COLLAPSIBLE APPENDICES (RAW AUDIT TABLES) ==================== -->
    <section id="sec-appendix" class="space-y-3">
      <!-- Appendix A: Taiwan Raw Spot/Futures Chips & Catalysts -->
      <details class="group rounded-2xl border border-[#1e293b] bg-[#111827]/80 overflow-hidden">
        <summary class="flex cursor-pointer items-center justify-between px-5 py-3.5 text-xs font-extrabold text-slate-300 hover:bg-[#1e293b]/50 transition">
          <span>附表 A｜台股三大交易所原始籌碼明細 &amp; 未來四週催化劑行事曆（點擊展開稽核實數）</span>
          <span class="font-mono-num text-[#38bdf8] group-open:rotate-180 transition-transform">▼</span>
        </summary>
        <div class="border-t border-[#1e293b] p-5 space-y-4">
          <div id="appTwKpiGrid" class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5"></div>
          <p id="appTwNote" class="rounded-xl border border-[#1e293b] bg-[#090e1a] p-3.5 text-xs text-slate-300 leading-relaxed"></p>
          <div>
            <h4 class="text-xs font-bold text-slate-300 mb-2">未來四週關鍵事件行事曆</h4>
            <div id="appCatalystsGrid" class="grid grid-cols-1 md:grid-cols-2 gap-2.5"></div>
          </div>
        </div>
      </details>

      <!-- Appendix B: 25 Cross-Assets Master Quote Table & Fed Policy -->
      <details class="group rounded-2xl border border-[#1e293b] bg-[#111827]/80 overflow-hidden">
        <summary class="flex cursor-pointer items-center justify-between px-5 py-3.5 text-xs font-extrabold text-slate-300 hover:bg-[#1e293b]/50 transition">
          <span>附表 B｜25 項跨資產全市場收盤基準表 &amp; Fed 政策定價明細（點擊展開）</span>
          <span class="font-mono-num text-[#38bdf8] group-open:rotate-180 transition-transform">▼</span>
        </summary>
        <div class="border-t border-[#1e293b] p-5 space-y-4">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div id="appFedSummary" class="text-xs text-slate-300"></div>
            <input id="assetSearchInput" type="text" placeholder="篩選資產名稱或類別..." class="w-full sm:w-56 rounded-lg border border-[#334155] bg-[#090e1a] px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-[#38bdf8] focus:outline-none" />
          </div>
          <div class="overflow-x-auto rounded-xl border border-[#1e293b]">
            <table class="min-w-full divide-y divide-[#1e293b] text-xs">
              <thead class="bg-[#1e293b]/70 text-[11px] text-slate-400">
                <tr>
                  <th class="px-3 py-2 text-left">類別</th>
                  <th class="px-3 py-2 text-left">資產名稱</th>
                  <th class="px-3 py-2 text-right">最新收盤</th>
                  <th class="px-3 py-2 text-right">單日變動</th>
                  <th class="px-3 py-2 text-left">波段脈絡</th>
                </tr>
              </thead>
              <tbody id="assetTableBody" class="divide-y divide-[#1e293b] bg-[#090e1a]/60"></tbody>
            </table>
          </div>
        </div>
      </details>
    </section>

  </main>

  <!-- JSON Import Modal -->
  <div id="jsonModal" class="hidden fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
    <div class="w-full max-w-2xl rounded-2xl border border-[#334155] bg-[#111827] p-5 shadow-2xl space-y-3">
      <div class="flex items-center justify-between">
        <h3 class="text-sm font-extrabold text-white">匯入自訂晨報 JSON（自動執行前端結構相容渲染）</h3>
        <button id="btnCloseJsonModal" type="button" class="text-slate-400 hover:text-white text-sm font-bold">✕</button>
      </div>
      <textarea id="jsonInputArea" rows="10" placeholder='{"schema_version": "2.0", "meta": {"date": "__DATE__"}, ...}' class="w-full rounded-xl border border-[#334155] bg-[#090e1a] p-3 font-mono-num text-xs text-[#38bdf8] focus:border-[#38bdf8] focus:outline-none"></textarea>
      <div class="flex justify-end gap-2">
        <button id="btnResetDefault" type="button" class="rounded-lg border border-[#334155] px-3.5 py-1.5 text-xs font-semibold text-slate-300 hover:text-white">還原內建 __DATE__</button>
        <button id="btnApplyJson" type="button" class="rounded-lg bg-[#38bdf8] px-4 py-1.5 text-xs font-extrabold text-slate-950 hover:bg-sky-300">套用渲染</button>
      </div>
    </div>
  </div>

  <footer class="border-t border-[#1e293b] py-6 text-center text-[11px] text-slate-500">
    全球宏觀與產業策略晨報 v2.2（Buy-Side 3-Minute Decision-Forcing Edition）｜檢核工具 <code class="text-slate-400">scripts/validate_brief.py</code>，封存狀態以頁首標示為準
  </footer>

  <script>
    // =========================================================================
    // 1. BUILT-IN DEFAULT_DATA (__DATE__ VERBATIM JSON)
    // =========================================================================
    const DEFAULT_DATA = __DEFAULT_DATA_JSON__;

    // =========================================================================
    // 2. STATE & HELPERS
    // =========================================================================
    const IS_ARCHIVE_PAGE = __IS_ARCHIVE_BOOL__;
    let currentData = structuredClone(DEFAULT_DATA);
    let availableDates = [DEFAULT_DATA.meta.date];
    let zFilter = 'extreme';
    let pairsChart = null;

    const NULL_BADGE = '<span class="inline-flex items-center rounded border border-slate-700 bg-slate-800/90 px-1.5 py-0.5 text-[10px] font-medium text-slate-400">未取得／Unclear</span>';

    function escapeHtml(str) {
      if (str == null) return '';
      return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function showToast(msg, tone = 'sky') {
      const banner = document.getElementById('toastBanner');
      const dot = document.getElementById('toastDot');
      const colors = { sky: 'bg-[#38bdf8]', emerald: 'bg-emerald-400', amber: 'bg-amber-400', rose: 'bg-rose-400' };
      dot.className = `h-2 w-2 shrink-0 rounded-full ${colors[tone] || colors.sky}`;
      document.getElementById('toastText').textContent = msg;
      banner.classList.remove('hidden');
      clearTimeout(window.__toastTimer);
      window.__toastTimer = setTimeout(() => banner.classList.add('hidden'), 3200);
    }

    function setSyncBadge(mode, dateLabel) {
      const badge = document.getElementById('syncBadge');
      if (mode === 'online') {
        badge.className = 'inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-bold text-emerald-400';
        badge.innerHTML = `<span class="h-1.5 w-1.5 rounded-full bg-emerald-400"></span>Live JSON (${escapeHtml(dateLabel)})`;
      } else if (mode === 'manual') {
        badge.className = 'inline-flex items-center gap-1.5 rounded-full border border-[#38bdf8]/40 bg-[#38bdf8]/15 px-2.5 py-0.5 text-[10px] font-bold text-[#38bdf8]';
        badge.innerHTML = '<span class="h-1.5 w-1.5 rounded-full bg-[#38bdf8]"></span>Custom JSON';
      } else {
        badge.className = 'inline-flex items-center gap-1.5 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 text-[10px] font-bold text-amber-400';
        badge.innerHTML = `<span class="h-1.5 w-1.5 rounded-full bg-amber-400"></span>Built-in ${escapeHtml(DEFAULT_DATA.meta.date)}`;
      }
    }

    function fmtTwdYi(sf, field, signed = false) {
      const decimals = 2;
      const bn = sf[field + '_twd_bn'];
      const yi = sf[field + '_twd_yi'] ?? (Number.isFinite(bn) ? bn * 10 : null);
      if (!Number.isFinite(yi)) return NULL_BADGE;
      const sign = signed && yi > 0 ? '+' : '';
      return `${sign}${yi.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })} 億`;
    }

    function fmtAssetClose(asset) {
      if (asset.close === null || asset.close === undefined) return NULL_BADGE;
      const n = Number(asset.close);
      const name = asset.name || '';
      if (name.includes('利差') || name.includes('OAS')) return `${n.toLocaleString('en-US')} bps`;
      if (name.includes('殖利率') || name.includes('TIPS') || name.includes('平衡通膨')) return `${n.toFixed(2)}%`;
      if (name.includes('原油') || name.includes('天然氣') || name.includes('期銅') || name.includes('黃金') || name.includes('比特幣')) {
        return `$${n.toLocaleString('en-US', { minimumFractionDigits: n < 100 ? 2 : 0, maximumFractionDigits: 3 })}`;
      }
      if (name.includes('新台幣')) return `${n.toFixed(3)}`;
      return n.toLocaleString('en-US', { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2 });
    }

    // Synthesize a clean v2 tactical view when loading older v1 6-module JSONs
    function synthesizeV2FromLegacyV1(data) {
      const meta = data.meta || {};
      const eb = meta.executive_brief || {};
      const sf = (data.taiwan_market_and_bottom_checklist || {}).spot_and_futures || {};
      const assets = (data.cross_assets_and_macro || {}).assets || [];
      const findA = kw => assets.find(a => (a.name || '').includes(kw)) || {};

      return {
        weekly_report_url: IS_ARCHIVE_PAGE ? './weekly/20261212.html' : 'archive/weekly/20261212.html',
        decision_header: {
          action_code: 'LEGACY_V1',
          action_delta: eb.action_note || meta.stance || '歷史存檔檢視模式',
          position_posture: `原始配置立場：${meta.stance || '—'}｜信心水準：${meta.confidence || '—'}`,
          headline_30s: meta.headline_thesis || '—',
          variant_perception: {
            focus_topic: `${meta.date || ''} 核心總體重點`,
            consensus: (eb.top_3_takeaways && eb.top_3_takeaways[0]) || meta.valuation_gap_status || '請參閱當日完整六模組快照',
            edge: (eb.top_3_takeaways && eb.top_3_takeaways[1]) || (eb.top_3_takeaways && eb.top_3_takeaways[2]) || '請點擊上方按鈕開啟當日完整六模組存檔快照'
          },
          event_fundamental_delta: { triggered: false }
        },
        block1_anomalies_and_zscores: {
          summary: '歷史 v1 存檔自動摘要（點擊上方黃色橫幅可開啟當日完整六模組獨立頁面）',
          alerts: [
            {
              metric: '外資上市現貨買賣超 / 成交額',
              category: '台股現貨籌碼',
              current_display: sf.twse_foreign_net_twd_bn != null ? `${(sf.twse_foreign_net_twd_bn * 10).toFixed(1)} 億` : '未取得',
              context_baseline: `上市成交額 ${sf.twse_turnover_twd_bn != null ? (sf.twse_turnover_twd_bn * 10).toFixed(0) + ' 億' : '—'}`,
              zscore: null,
              z_window: 'v1',
              severity: 'watch',
              signal: sf.note || '詳見附表 A'
            },
            {
              metric: '外資台指期淨未平倉 & 夜盤',
              category: '台股期權籌碼',
              current_display: sf.foreign_txf_net_oi != null ? `${sf.foreign_txf_net_oi.toLocaleString()} 口` : '未取得',
              context_baseline: `夜盤收盤 ${sf.txf_night_close || '—'}｜P/C Ratio ${sf.options_pc_ratio_oi_pct || '—'}%`,
              zscore: null,
              z_window: 'v1',
              severity: 'extreme_neg',
              signal: '歷史期權籌碼快照'
            }
          ]
        },
        block2_vol_and_cross_asset_thermometer: {
          vix_term_structure: { vix: findA('VIX').close, vix3m: null, ratio: null, status_label: `VIX 收盤 ${findA('VIX').close ?? '—'}`, tone: 'amber', detail: findA('VIX').range_note || '—' },
          implied_move: { spy_straddle_pct: null, spy_detail: findA('S&P 500').range_note || '—', qqq_detail: findA('那斯達克').range_note || '—', txo_note: '', tone: 'sky', verdict: '歷史 v1 存檔未記錄選擇權跨式報價' },
          credit_pulse: { hyg_lqd_ratio: null, hy_oas_bps: findA('高收益債').close, ig_oas_bps: findA('投資級債').close, tone: 'amber', verdict: findA('高收益債').range_note || '—' },
          real_eyg_and_corr: { sp500_close: findA('S&P 500').close, nominal_10y_pct: findA('10 年期公債').close, tips_10y_pct: findA('TIPS').close, regime_label: '歷史估值快照', tone: 'sky', verdict: meta.valuation_gap_status || '—' },
          market_breadth: { rsp_spy_20d_pct: null, sox_spy_20d_pct: null, tone: 'sky', verdict: findA('費城半導體').range_note || '—' }
        },
        block3_event_payoff_and_hard_triggers: {
          event_banner: '歷史當日三大觸發條件（由 v1 Executive Brief 自動映射）',
          payoff_matrix: ((data.commodities_sentiment_and_scenarios || {}).scenarios || []).map(s => ({
            scenario: `${s.name}｜${s.label}`,
            prob_pct: s.probability_pct,
            tone: s.name.includes('Bull') ? 'emerald' : (s.name.includes('Bear') ? 'rose' : 'sky'),
            market_reaction: s.key_assumptions,
            execution_order: `觸發門檻：${s.trigger}`
          })),
          hard_triggers: {
            add_risk_gates: (eb.triggers || []).map(t => ({ indicator: t.title, rule: t.detail, current: 'v1 存檔', distance: '—', met: false })),
            stop_hedge_gates: ((data.taiwan_market_and_bottom_checklist || {}).bottom_signals || []).slice(0, 3).map(b => ({ indicator: b.signal, rule: b.target_gate, current: b.status, distance: '—', triggered: false }))
          }
        },
        block4_relative_value_pairs: [
          {
            id: 'LEGACY-ROTATION',
            title: '當日美股類股輪動與台股核心供應鏈觀察（v1 存檔）',
            long_leg: '高現金流核心硬體／防禦資產',
            short_leg: '負 FCF 高資本密集度組',
            current_ratio: 1.0,
            chg_5d_pct: 0,
            chg_20d_pct: 0,
            zscore_60d: 0,
            sparkline_20d: [1, 1],
            fundamental_edge: ((data.us_cashflow_penetration || {}).sector_rotation || {}).relative_price || '請開啟當日完整六模組存檔檢視美股 7 巨頭與台股 7 核心企業完整財報表。',
            trade_execution: ((data.us_cashflow_penetration || {}).sector_rotation || {}).counter_evidence || '—',
            reward_risk: '詳見當日完整快照',
            hard_invalidation: '—'
          }
        ]
      };
    }

    // =========================================================================
    // 3. RENDERERS (4 TACTICAL BLOCKS + APPENDICES)
    // =========================================================================
    function renderAll(data) {
      currentData = data;
      const review = document.getElementById('dailyExceptionSummary');
      if (review) review.hidden = data.meta?.date !== DEFAULT_DATA.meta.date;
      const meta = data.meta || {};
      const isV2 = String(data.schema_version || '').startsWith('2.') && !!data.tactical_v2;
      const tv2 = isV2 ? data.tactical_v2 : synthesizeV2FromLegacyV1(data);

      // Header metadata
      document.getElementById('headerDateBadge').textContent = meta.date || '—';
      const qa = document.getElementById('qaConfidence');
      const correction = meta.revision?.mode === 'RETROSPECTIVE_CORRECTION';
      const verified = !correction && data.audit_hooks?.mode === 'FORWARD' && data.audit_hooks.date === meta.date;
      const low = verified && data.qa_summary?.confidence_badge === 'LOW_CONFIDENCE';
      const passed = verified && data.qa_summary?.confidence_badge === 'PASSED';
      qa.style.color = passed ? '#34d399' : '#fcd34d';
      qa.textContent = low ? '低信心 LOW_CONFIDENCE · ' + data.qa_summary.warnings.length + ' 項警告'
        : passed ? 'QA 檢核通過 ✓' : correction ? '回溯修訂 · 未封存，不計入績效' : '未封存，暫不計績效';
      qa.title = low ? data.qa_summary.warnings.join(' · ') : '';
      const policy = data.handoff;
      const badge = document.getElementById('anchorBadge');
      badge.textContent = policy ? policy.status + ' · ' + policy.anchor_id + ' · 股票上限 ' + policy.max_equity_exposure_pct + '%' : '';
      badge.style.color = policy?.reduce_only ? '#fda4af' : '#7dd3fc';
      document.getElementById('headerCutoff').textContent = meta.cutoff_taipei || '—';
      document.getElementById('metaUsDate').textContent = meta.us_trade_date || '—';
      document.getElementById('metaTwDate').textContent = meta.tw_trade_date || '—';
      document.getElementById('metaNightDate').textContent = meta.night_futures_official_date || '—';

      // Legacy v1 banner handling
      const legacyBanner = document.getElementById('legacyV1Banner');
      if (!isV2 && meta.date) {
        const ymd = meta.date.replace(/-/g, '');
        document.getElementById('legacyArchiveLink').href = IS_ARCHIVE_PAGE ? `./${ymd}.html` : `archive/${ymd}.html`;
        legacyBanner.classList.remove('hidden');
      } else {
        legacyBanner.classList.add('hidden');
      }

      // Weekly report dual-track link
      const wkHref = IS_ARCHIVE_PAGE
        ? (tv2.weekly_report_url ? tv2.weekly_report_url.replace(/^archive\//, './') : './weekly/20261212.html')
        : (tv2.weekly_report_url || 'archive/weekly/20261212.html');
      document.getElementById('weeklyTrackLink').href = wkHref;
      const navWeeklyBtn = document.querySelector('#ares-brief-nav .ares-nav-weekly');
      if (navWeeklyBtn) navWeeklyBtn.href = wkHref;

      // Decision Header
      const dh = tv2.decision_header || {};
      const code = dh.action_code || 'NO_ACTION';
      const codeBadge = document.getElementById('actionCodeBadge');
      const codeStyles = {
        NO_ACTION: 'border-amber-500/50 bg-amber-500/15 text-amber-300',
        ADD_RISK: 'border-emerald-500/50 bg-emerald-500/15 text-emerald-300',
        HEDGE_REDUCE: 'border-rose-500/50 bg-rose-500/15 text-rose-300',
        LEGACY_V1: 'border-slate-500/50 bg-slate-500/15 text-slate-300'
      };
      codeBadge.className = `rounded-md border px-2.5 py-0.5 font-mono-num text-xs font-extrabold ${codeStyles[code] || codeStyles.NO_ACTION}`;
      codeBadge.textContent = code.replace('_', ' ');
      document.getElementById('actionDeltaText').textContent = dh.action_delta || '—';
      document.getElementById('positionPostureText').textContent = dh.position_posture || '';
      document.getElementById('headline30sText').textContent = dh.headline_30s || meta.headline_thesis || '—';

      const vp = dh.variant_perception || {};
      document.getElementById('vpTopicLabel').textContent = vp.focus_topic || '';
      document.getElementById('vpConsensusText').textContent = vp.consensus || '—';
      document.getElementById('vpEdgeText').textContent = vp.edge || '—';

      // Event-Triggered Fundamental Delta
      const ed = dh.event_fundamental_delta || {};
      const edBox = document.getElementById('eventDeltaBox');
      if (ed.triggered) {
        edBox.classList.remove('hidden');
        document.getElementById('eventDeltaBadge').textContent = ed.badge || 'EVENT DELTA';
        document.getElementById('eventDeltaTitle').textContent = ed.title || '';
        document.getElementById('eventDeltaMetrics').innerHTML = (ed.metrics || []).map(m => {
          const cls = m.tone === 'positive'
            ? 'border-emerald-500/30 bg-emerald-950/25 text-emerald-300'
            : (m.tone === 'negative' ? 'border-rose-500/35 bg-rose-950/30 text-rose-300' : 'border-slate-700 bg-[#090e1a] text-slate-200');
          return `
            <div class="rounded-lg border p-2.5 ${cls}">
              <div class="text-[10px] font-bold text-slate-400">${escapeHtml(m.label)}</div>
              <div class="font-mono-num text-xs sm:text-sm font-extrabold mt-0.5">${escapeHtml(m.value)}</div>
              <div class="text-[10px] opacity-85 mt-0.5">${escapeHtml(m.vs_est)}</div>
            </div>
          `;
        }).join('');
        document.getElementById('eventDeltaImplication').textContent = ed.implication || '';
      } else {
        edBox.classList.add('hidden');
      }

      renderMacroDesk(tv2.macro_desk || null);
      renderBlock1(tv2.block1_anomalies_and_zscores || {});
      renderBlock2(tv2.block2_vol_and_cross_asset_thermometer || {});
      renderBlock3(tv2.block3_event_payoff_and_hard_triggers || {});
      renderBlock4(tv2.block4_relative_value_pairs || [], tv2.macro_desk || null);
      renderAppendices(data);
    }

    function renderMacroDesk(md) {
      const regPill = document.getElementById('regimePill');
      const evtPill = document.getElementById('eventPill');
      const liqStrip = document.getElementById('b1LiquidityStrip');
      const cardAHero = document.getElementById('b2CardAHero');
      const cardBHost = document.getElementById('b2CardBHost');
      if (!md) {
        if (regPill) regPill.classList.add('hidden');
        if (evtPill) evtPill.classList.add('hidden');
        if (liqStrip) liqStrip.classList.add('hidden');
        if (cardAHero) cardAHero.classList.add('hidden');
        if (cardBHost) cardBHost.classList.add('hidden');
        return;
      }

      // Top bar Regime vs Event pills
      const rve = md.regime_vs_event || {};
      if (regPill && rve.regime_level) {
        regPill.textContent = `結構體制：${rve.regime_level}`;
        regPill.title = rve.regime_summary || '';
        regPill.classList.remove('hidden');
      }
      if (evtPill && rve.event_level) {
        evtPill.textContent = `事件層：${rve.event_level}`;
        evtPill.title = rve.event_summary || '';
        evtPill.classList.remove('hidden');
      }

      // Block 1: 4-Capsule Liquidity Plumbing Strip
      const lp = md.liquidity_plumbing || {};
      const tips = lp.tips_10y || {};
      const nl = lp.net_liquidity || {};
      const jpy = lp.jpy_carry || {};
      const hy = lp.hy_oas || {};
      const vixRatioDisp = lp.vix_vix3m_ratio != null ? Number(lp.vix_vix3m_ratio).toFixed(3) : '—';
      const vixLight = lp.vix_vix3m_ratio != null && lp.vix_vix3m_ratio >= 1.0 ? '🔴 倒掛警戒' : (lp.vix_vix3m_ratio >= 0.92 ? '🟡 偏平警戒' : '🟢 期限正常');
      if (liqStrip) {
        liqStrip.innerHTML = `
          <div class="rounded-xl border border-[#1e293b] bg-[#090e1a]/95 p-3 space-y-1">
            <div class="text-[10px] font-mono-num font-bold uppercase text-slate-400">10Y 實質利率 (TIPS)</div>
            <div class="font-mono-num text-sm sm:text-base font-extrabold text-amber-300">${tips.tips_10y_pct != null ? tips.tips_10y_pct + '%' : '—'} <span class="text-xs font-semibold text-slate-300">(${tips.chg_1d_bps != null ? (tips.chg_1d_bps > 0 ? '+' : '') + tips.chg_1d_bps + ' bp' : '—'})</span></div>
            <div class="text-[10px] font-mono-num text-slate-400">平衡通膨 ${tips.breakeven_10y_pct != null ? tips.breakeven_10y_pct + '%' : '—'}｜高實質利率壓抑估值</div>
          </div>
          <div class="rounded-xl border border-[#1e293b] bg-[#090e1a]/95 p-3 space-y-1">
            <div class="text-[10px] font-mono-num font-bold uppercase text-slate-400">美元淨流動性 (H.4.1)</div>
            <div class="font-mono-num text-sm sm:text-base font-extrabold text-emerald-300">${nl.net_liquidity_usd_tn != null ? '$' + nl.net_liquidity_usd_tn + 'T' : '—'} <span class="text-xs font-bold">${escapeHtml(nl.direction || '')}</span></div>
            <div class="text-[10px] font-mono-num text-slate-400">週變動 ${nl.chg_wow_usd_bn != null ? (nl.chg_wow_usd_bn >= 0 ? '+' : '') + '$' + nl.chg_wow_usd_bn + 'B' : '—'}｜${escapeHtml(nl.as_of || '')}</div>
          </div>
          <div class="rounded-xl border border-[#1e293b] bg-[#090e1a]/95 p-3 space-y-1">
            <div class="text-[10px] font-mono-num font-bold uppercase text-slate-400">日圓套利溫度計</div>
            <div class="font-mono-num text-sm sm:text-base font-extrabold text-sky-300">USD/JPY ${jpy.usd_jpy != null ? jpy.usd_jpy.toFixed(2) : '—'}</div>
            <div class="text-[10px] font-mono-num text-slate-400">1D ${jpy.chg_1d_pct != null ? (jpy.chg_1d_pct >= 0 ? '+' : '') + jpy.chg_1d_pct + '%' : '—'} · 5D ${jpy.chg_5d_pct != null ? (jpy.chg_5d_pct >= 0 ? '+' : '') + jpy.chg_5d_pct + '%' : '—'}</div>
          </div>
          <div class="rounded-xl border border-[#1e293b] bg-[#090e1a]/95 p-3 space-y-1">
            <div class="text-[10px] font-mono-num font-bold uppercase text-slate-400">信用與恐慌雙燈</div>
            <div class="font-mono-num text-sm sm:text-base font-extrabold text-white">HY ${hy.hy_oas_bps ?? '—'} <span class="text-xs text-slate-400">/</span> VIX比 ${vixRatioDisp}</div>
            <div class="text-[10px] font-mono-num text-amber-300">${escapeHtml(hy.status || '')} · ${vixLight}</div>
          </div>
        `;
        liqStrip.classList.remove('hidden');
      }

      // Block 2 Hero: Card A (Foreign Real Intent Matrix - Spectrum + 4 Yes/No Tiles)
      const fim = md.foreign_intent_matrix || {};
      const sbl = fim.sbl || {};
      const tiles = fim.intent_tiles || [
        {
          q: '期貨空單重不重？',
          verdict: Math.abs(fim.foreign_txf_net_oi || 0) >= 80000 ? '避險偏高' : '中性可控',
          cls: Math.abs(fim.foreign_txf_net_oi || 0) >= 80000 ? 'is-red' : 'is-green',
          meta: `名目比 ${fim.notional_hedge_ratio_pct ?? '—'}% · 空單 ${fim.notional_short_yi ? fim.notional_short_yi.toLocaleString() + ' 億' : '—'}`
        },
        {
          q: '外資錢匯出了嗎？',
          verdict: (fim.usd_twd_close || 33) < 33.25 ? '未匯出' : '匯出警戒',
          cls: (fim.usd_twd_close || 33) < 33.25 ? 'is-green' : 'is-red',
          meta: `${fim.usd_twd_chg_label || '台幣穩'}（${fim.usd_twd_close ?? '—'}）`
        },
        {
          q: '現貨／借券在倒嗎？',
          verdict: (fim.twse_foreign_net_yi || 0) >= 0 && (sbl.sbl_chg_wan_lots || 0) <= 0 ? '反手回補' : '偏空調節',
          cls: (fim.twse_foreign_net_yi || 0) >= 0 && (sbl.sbl_chg_wan_lots || 0) <= 0 ? 'is-green' : 'is-amber',
          meta: `現貨 ${fim.twse_foreign_net_yi >= 0 ? '+' : ''}${fim.twse_foreign_net_yi ?? '—'} 億 · 借券 ${sbl.sbl_chg_wan_lots > 0 ? '+' : ''}${sbl.sbl_chg_wan_lots ?? '—'} 萬張`
        },
        {
          q: '散戶融資過熱嗎？',
          verdict: (fim.margin_chg_yi || 0) <= 0 ? '槓桿沉澱' : '散戶進場',
          cls: (fim.margin_chg_yi || 0) <= 0 ? 'is-green' : 'is-amber',
          meta: `上市融資 ${fim.margin_chg_yi > 0 ? '+' : ''}${fim.margin_chg_yi ?? '—'} 億`
        }
      ];
      const redCnt = tiles.filter(t => t.cls === 'is-red').length;
      const greenCnt = tiles.filter(t => t.cls === 'is-green').length;
      const amberCnt = tiles.filter(t => t.cls === 'is-amber').length;
      const score = fim.intent_score != null ? Number(fim.intent_score) : (redCnt * 3 + amberCnt * 1.5 + 1.2);
      const overrideRed = tiles[1]?.cls === 'is-red' && tiles[2]?.cls !== 'is-green';
      const posPct = overrideRed ? 88 : Math.min(Math.max(Math.round(score * 10), 5), 95);
      const badgeCls = overrideRed || posPct >= 70 ? 'is-red' : (posPct >= 35 ? 'is-amber' : 'is-green');
      const stageIdx = overrideRed || posPct >= 70 ? 2 : (posPct >= 35 ? 1 : 0);
      const countSummary = [redCnt ? `${redCnt} 紅` : '', amberCnt ? `${amberCnt} 黃` : '', greenCnt ? `${greenCnt} 綠` : ''].filter(Boolean).join(' ');

      const cleanIntentLabel = (fim.intent_label || '高防禦避險').replace(/^[\p{Extended_Pictographic}\uFE0F\s]+/u, '').trim();
      if (cardAHero) {
        cardAHero.innerHTML = `
          <section class="fi-card" aria-label="外資真實意圖矩陣">
            <div class="fi-header">
              <h3 class="fi-title">Card A｜外資真實意圖矩陣</h3>
              <span class="fi-badge ${badgeCls}">● ${escapeHtml(cleanIntentLabel)}（${countSummary}）</span>
            </div>
            <div class="fi-spectrum">
              <div class="fi-track"><div class="fi-marker" style="--pos: ${posPct}%;"></div></div>
              <div class="fi-scale">
                <span class="${stageIdx === 0 ? 'is-active' : ''}">順風承接</span>
                <span class="${stageIdx === 1 ? 'is-active' : ''}">高防禦避險</span>
                <span class="${stageIdx === 2 ? 'is-active' : ''}">真撤資警戒</span>
              </div>
            </div>
            <div class="fi-grid">
              ${tiles.map(t => `
                <div class="fi-tile ${t.cls}">
                  <div class="fi-q-row">
                    <span class="fi-q">${escapeHtml(t.q)}</span>
                    ${t.rebalance_tag ? `<span class="fi-rebal-tag">${escapeHtml(t.rebalance_tag)}</span>` : ''}
                  </div>
                  <strong class="fi-verdict"><i class="fi-dot"></i>${escapeHtml(t.verdict)}</strong>
                  <span class="fi-meta">${escapeHtml(t.meta)}</span>
                </div>
              `).join('')}
            </div>
          </section>
        `;
        cardAHero.classList.remove('hidden');
      }

      // Block 2 Bottom-Left: Card B (APAC Tech Pool + Mechanical Selling Radar)
      const mr = md.mechanical_radar || {};
      const apac = md.apac_tech_pool || {};
      const adr = apac.tsm_adr || {};
      const peersHtml = (apac.peers || []).map(p => {
        const cls = p.chg_5d_pct >= 0 ? 'text-emerald-400' : 'text-rose-400';
        return `<span class="inline-flex items-center gap-1 rounded border border-slate-800 bg-[#111827] px-2 py-0.5 font-mono-num text-[11px]"><strong class="text-slate-200">${escapeHtml(p.name)}</strong><span class="${cls}">5D ${p.chg_5d_pct >= 0 ? '+' : ''}${p.chg_5d_pct}%</span></span>`;
      }).join('');

      if (cardBHost) {
        cardBHost.innerHTML = `
          <div class="h-full rounded-xl border border-[#38bdf8]/35 bg-[#090e1a]/95 p-4 flex flex-col justify-between space-y-3">
            <div class="space-y-2.5">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span class="font-mono-num text-[10px] font-bold uppercase text-[#38bdf8]">CARD B // APAC POOL &amp; MECHANICAL RADAR</span>
                  <h3 class="text-xs sm:text-sm font-extrabold text-white">亞太科技資金池 ＋ 機械賣壓雷達</h3>
                </div>
                <span class="rounded-md border border-slate-700 bg-[#111827] px-2 py-0.5 font-mono-num text-[11px] font-bold text-sky-300">TSM ADR +${adr.premium_pct ?? '—'}% (1Y P${adr.pctile_1y ?? '—'})</span>
              </div>
              <div class="flex flex-wrap gap-1.5">${peersHtml}</div>
            </div>
            <div class="grid grid-cols-2 gap-2 font-mono-num pt-2 border-t border-slate-800/80">
              <div class="rounded-lg border border-rose-500/30 bg-rose-950/20 p-2">
                <div class="text-[10px] text-slate-400">20日實現波動率 (Vol-Control)</div>
                <div class="text-xs font-extrabold text-rose-300 mt-0.5">SPX ${mr.spx_rv20_pct ?? '—'}% · SOX ${mr.sox_rv20_pct ?? '—'}%</div>
                <div class="text-[10px] text-rose-200/90 mt-0.5">${escapeHtml(mr.vol_control_status || '')}</div>
              </div>
              <div class="rounded-lg border border-slate-800 bg-[#111827] p-2">
                <div class="text-[10px] text-slate-400">CTA 均線距離 &amp; Gamma 狀態</div>
                <div class="text-xs font-extrabold text-slate-100 mt-0.5">SPX 20MA ${mr.spx_vs_ma20_pct >= 0 ? '+' : ''}${mr.spx_vs_ma20_pct ?? '—'}% · 50MA ${mr.spx_vs_ma50_pct >= 0 ? '+' : ''}${mr.spx_vs_ma50_pct ?? '—'}%</div>
                <div class="text-[10px] text-emerald-300 mt-0.5">${escapeHtml(mr.gamma_state || '')}</div>
              </div>
            </div>
          </div>
        `;
        cardBHost.classList.remove('hidden');
      }
    }

    function renderBlock1(b1) {
      const limit = currentData.handoff?.z_threshold ?? 1.5;
      const allAlerts = b1.alerts || [];
      const isCoreExtreme = a => (a.zscore != null && Math.abs(a.zscore) >= limit) || /ADR|套利/.test(a.metric || '');
      const extremeCount = allAlerts.filter(isCoreExtreme).length;
      const twCount = allAlerts.filter(a => (a.category || '').includes('台')).length;
      if (zFilter === 'extreme' && extremeCount === 0) zFilter = 'all';

      const btnExt = document.querySelector('[data-zfilter="extreme"]');
      const btnAll = document.querySelector('[data-zfilter="all"]');
      const btnTw = document.querySelector('[data-zfilter="tw"]');
      if (btnExt) btnExt.textContent = `|Z| ≥ ${limit}σ 極端亮燈 (${extremeCount})`;
      if (btnAll) btnAll.textContent = `全部訊號 (${allAlerts.length})`;
      if (btnTw) btnTw.textContent = `台股微結構／套利 (${twCount})`;
      document.querySelectorAll('.z-filter-btn').forEach(b => {
        const active = b.dataset.zfilter === zFilter;
        b.className = active
          ? 'z-filter-btn rounded-lg border border-[#38bdf8] bg-[#38bdf8]/15 px-3 py-1 font-bold text-[#38bdf8]'
          : 'z-filter-btn rounded-lg border border-[#334155] bg-[#090e1a] px-3 py-1 font-semibold text-slate-300 hover:text-white';
      });

      document.getElementById('b1Summary').textContent = b1.summary || '';
      const alerts = allAlerts.filter(a => {
        if (zFilter === 'extreme') return isCoreExtreme(a);
        if (zFilter === 'tw') return (a.category || '').includes('台');
        return true;
      });

      document.getElementById('b1AlertsGrid').innerHTML = alerts.map(a => {
        const z = a.zscore;
        const isExtreme = z != null && Math.abs(z) >= limit;
        const cardCls = a.severity === 'extreme_neg'
          ? 'border-rose-500/45 bg-rose-950/15'
          : (a.severity === 'extreme_pos' ? 'border-emerald-500/45 bg-emerald-950/15' : 'border-[#1e293b] bg-[#090e1a]/90');
        const zBadgeCls = a.severity === 'extreme_neg'
          ? 'bg-rose-500/20 text-rose-300 border-rose-500/40'
          : (a.severity === 'extreme_pos' ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' : 'bg-amber-500/15 text-amber-300 border-amber-500/30');

        // Visual Z-bar (-3 to +3 mapped to 0%..100%, center 50%)
        let barHtml = '';
        if (z != null) {
          const clamped = Math.max(-3, Math.min(3, Number(z)));
          const leftPct = clamped >= 0 ? 50 : 50 + (clamped / 3) * 50;
          const widthPct = (Math.abs(clamped) / 3) * 50;
          const barColor = clamped < 0 ? 'bg-rose-500' : 'bg-emerald-400';
          barHtml = `
            <div class="space-y-1 pt-1">
              <div class="relative h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                <div class="absolute top-0 bottom-0 left-1/2 w-px bg-slate-500"></div>
                <div class="absolute top-0 bottom-0 ${barColor} rounded-full" style="left:${leftPct}%;width:${widthPct}%"></div>
              </div>
              <div class="flex justify-between text-[9px] font-mono-num text-slate-500">
                <span>-3&sigma;</span><span>-${Number(limit)}&sigma;</span><span>均值 0</span><span>+${Number(limit)}&sigma;</span><span>+3&sigma;</span>
              </div>
            </div>
          `;
        }

        return `
          <div class="rounded-xl border p-4 space-y-2.5 ${cardCls}">
            <div class="flex items-start justify-between gap-2">
              <div>
                <span class="text-[10px] font-mono-num font-bold uppercase tracking-wider text-slate-400">${escapeHtml(a.category)}</span>
                <h3 class="text-xs sm:text-sm font-extrabold text-white mt-0.5">${escapeHtml(a.metric)}</h3>
                ${z != null && Number.isInteger(a.sample_days) && a.sample_days < 60 ?
                  `<span class="text-[11px] font-bold text-amber-300">LOW_CONFIDENCE · n=${a.sample_days}</span>` : ''}
              </div>
              <span class="shrink-0 rounded border px-2 py-0.5 font-mono-num text-xs font-extrabold ${zBadgeCls}">
                ${z != null ? `${z > 0 ? '+' : ''}${Number(z).toFixed(2)}&sigma; (${escapeHtml(a.z_window)})` : 'SNAPSHOT'}
              </span>
            </div>
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <span class="font-mono-num text-base font-extrabold text-white">${escapeHtml(a.current_display)}</span>
              <span class="text-[11px] text-slate-400">${escapeHtml(a.context_baseline)}</span>
            </div>
            ${barHtml}
            <p class="text-xs text-slate-200 leading-relaxed border-t border-slate-800/80 pt-2">${escapeHtml(a.signal)}</p>
          </div>
        `;
      }).join('');
    }

    function renderBlock2(b2) {
      const vt = b2.vix_term_structure || {};
      const im = b2.implied_move || {};
      const rc = b2.real_eyg_and_corr || {};
      const mb = b2.market_breadth || {};

      const toneMap = {
        rose: 'border-rose-500/35 text-rose-300 bg-rose-500/15',
        emerald: 'border-emerald-500/35 text-emerald-300 bg-emerald-500/15',
        amber: 'border-amber-500/35 text-amber-300 bg-amber-500/15',
        sky: 'border-[#38bdf8]/35 text-[#38bdf8] bg-[#38bdf8]/15'
      };

      // Primary Card 3 (Bottom-Right): VIX Term Structure + compact inline straddle note when live/weekend
      const straddleLine = im.spy_straddle_pct != null
        ? `<div class="text-[11px] font-mono-num text-sky-300 pt-1">ATM 隱含振幅：SPY ±${im.spy_straddle_pct}% / QQQ ±${im.qqq_straddle_pct}%</div>`
        : `<div class="text-[10px] font-mono-num text-slate-500 pt-1">ATM 隱含振幅：休市無實盤期權鏈（自動隱藏）</div>`;

      const vixHost = document.getElementById('b2VixCardHost');
      if (vixHost) {
        vixHost.innerHTML = `
          <div class="h-full rounded-xl border border-[#1e293b] bg-[#090e1a]/95 p-4 flex flex-col justify-between space-y-2.5">
            <div class="space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <span class="font-mono-num text-[10px] font-bold text-slate-500">VOL TERM STRUCTURE</span>
                <span class="rounded border px-2 py-0.5 text-[10px] font-bold ${toneMap[vt.tone || 'amber']}">${escapeHtml(vt.status_label || '期限監控')}</span>
              </div>
              <h3 class="text-xs sm:text-sm font-extrabold text-white">波動率期限結構 (VIX / VIX3M)</h3>
              <div class="font-mono-num text-lg font-extrabold text-white">${vt.ratio != null ? vt.ratio.toFixed(3) + 'x' : (vt.vix != null ? 'VIX ' + vt.vix : '—')}</div>
              <div class="text-[11px] font-mono-num text-slate-400">${vt.vix3m != null ? `VIX ${vt.vix} / VIX3M ${vt.vix3m}｜60D Z: ${vt.zscore_60d > 0 ? '+' : ''}${vt.zscore_60d ?? '—'}σ` : ''}</div>
              ${straddleLine}
            </div>
            <p class="text-xs text-slate-300 leading-relaxed border-t border-slate-800/80 pt-2">${escapeHtml(vt.detail || '—')}</p>
          </div>
        `;
      }

      // Collapsible Drawer: Merged Real EYG + Stock-Bond Correlation & Market Breadth (HYG/LQD duplicate removed!)
      const corrBadge = rc.spy_vs_tlt_price_20d == null
        ? '資料待確認'
        : (rc.spy_vs_tlt_price_20d < -0.20 ? '股債負相關' : (rc.spy_vs_tlt_price_20d > 0.20 ? '股債正相關' : '中性脫鉤'));
      const drawerCards = [
        {
          tag: 'REAL EYG & STOCK-BOND CORR',
          title: '動態實質利差 (Fwd E/P − 10Y TIPS) & 股債相關',
          main: rc.real_eyg_bps != null ? `實質利差 +${rc.real_eyg_bps} bps` : `10Y ${rc.nominal_10y_pct ?? '—'}%`,
          sub: `${rc.forward_ep_pct != null ? `Fwd E/P ${rc.forward_ep_pct}% − TIPS ${rc.tips_10y_pct}%` : ''}｜SPY/TLT ${rc.spy_vs_tlt_price_20d != null ? (rc.spy_vs_tlt_price_20d > 0 ? '+' : '') + rc.spy_vs_tlt_price_20d.toFixed(2) : '—'} (20D) · SPY/10Y ${rc.spy_10y_yield_corr_20d ?? '—'}`,
          badge: `${rc.regime_label || '估值定錨'} · ${corrBadge}`,
          tone: rc.tone || 'amber',
          body: rc.verdict || '—'
        },
        {
          tag: 'INTERNAL BREADTH',
          title: '市場內部廣度 (RSP/SPY & SOX/SPY)',
          main: mb.rsp_spy_20d_pct != null ? `RSP/SPY ${mb.rsp_spy_20d_pct > 0 ? '+' : ''}${mb.rsp_spy_20d_pct}% (20D)` : '—',
          sub: mb.sox_spy_20d_pct != null ? `SOX/SPY 20D ${mb.sox_spy_20d_pct}% (${mb.sox_spy_z60}σ)｜RSP Z: +${mb.rsp_spy_z60}σ` : '',
          badge: '等權防禦 vs 半導體權值',
          tone: 'sky',
          body: mb.verdict || '—'
        }
      ];

      document.getElementById('b2GaugesGrid').innerHTML = drawerCards.map(c => `
        <div class="rounded-xl border border-[#1e293b] bg-[#111827]/90 p-3.5 flex flex-col justify-between space-y-2">
          <div class="space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="font-mono-num text-[10px] font-bold text-slate-500">${escapeHtml(c.tag)}</span>
              <span class="rounded border px-2 py-0.5 text-[10px] font-bold ${toneMap[c.tone] || toneMap.sky}">${escapeHtml(c.badge)}</span>
            </div>
            <h3 class="text-xs font-extrabold text-slate-200">${escapeHtml(c.title)}</h3>
            <div class="font-mono-num text-base font-extrabold text-white">${escapeHtml(String(c.main))}</div>
            <div class="text-[11px] font-mono-num text-slate-400">${escapeHtml(c.sub)}</div>
          </div>
          <p class="text-xs text-slate-300 leading-relaxed border-t border-slate-800/80 pt-2">${escapeHtml(c.body)}</p>
        </div>
      `).join('');
    }

    function renderTierCard(td) {
      const host = document.getElementById('b3TierHost');
      if (!host) return;
      if (!td) { host.innerHTML = ''; return; }
      const map = {
        HEDGE:       { card: ' is-hedge', sum: 'is-red',   cls: ['is-locked', 'is-locked', 'is-locked'] },
        ROTATE_ONLY: { card: '',          sum: 'is-sky',   cls: ['is-current', 'is-locked', 'is-locked'] },
        SCALE_IN:    { card: '',          sum: 'is-amber', cls: ['is-unlocked', 'is-current tone-amber', 'is-locked'] },
        FULL_ADD:    { card: '',          sum: 'is-green', cls: ['is-unlocked', 'is-unlocked', 'is-current tone-green'] }
      }[td.tier] || { card: '', sum: 'is-sky', cls: ['is-locked', 'is-locked', 'is-locked'] };
      const pill = c => c.includes('is-current') ? '目前軌道' : (c.includes('is-unlocked') ? '已解鎖' : '未解鎖');
      const steps = [
        ['TIER 0', '艙內換股', 'AI ≤ 25%', '不增加總曝險；可於現有額度內賣弱換強，或執行中性對沖配對。', '條件：Stop 紅線全未破 ＋ 配對比值止穩'],
        ['TIER 1', '試單加碼', 'AI ≤ 35%', '允許分批進場 1/3 目標倉位，溫和拉高淨多頭水位。', '條件：結構綠燈過 2/3 且外資意圖非紅燈'],
        ['TIER 2', '全面加碼', 'AI ≤ 45%', '總經與籌碼全面轉強，解鎖 Block 04 滿倉與趨勢加碼。', '條件：結構綠燈 3/3 全過且外資意圖非紅燈']
      ];
      const passedN = (td.gates || []).filter(g => g.passed).length;
      host.innerHTML = `
        <section class="b3-tier-card${map.card}" aria-label="Block 03 資金分軌解鎖狀態">
          <div class="b3-tier-head">
            <h3 class="b3-tier-title">資金分軌解鎖狀態（Tier 0–2）</h3>
            <span class="b3-tier-summary ${map.sum}">● ${escapeHtml(td.summary_badge || '')}</span>
          </div>
          <div class="b3-hedge-alert" role="alert">已觸發 Stop / Hedge 強制避險紅線：暫停所有換股與新倉配置，AI 上限縮減至 15%，現金拉高至 50%。</div>
          <div class="b3-tier-steps">
            ${steps.map((s, i) => `
              <div class="b3-step ${map.cls[i]}">
                <div class="b3-step-top"><span class="b3-step-label">${s[0]}</span><span class="b3-step-pill">${pill(map.cls[i])}</span></div>
                <div class="b3-step-name"><span>${s[1]}</span><span class="b3-cap">${s[2]}</span></div>
                <p class="b3-step-desc">${s[3]}</p>
                <div class="b3-step-cond">${s[4]}</div>
              </div>`).join('')}
          </div>
          <div class="b3-gates-bar">
            <span class="b3-gates-title">結構門檻 (${passedN}/3)：</span>
            ${(td.gates || []).map(g => `<span class="b3-gate-chip ${g.passed ? 'is-pass' : 'is-fail'}"><i class="b3-dot"></i>${escapeHtml(g.label)}</span>`).join('')}
          </div>
        </section>`;
    }

    function renderBlock3(b3) {
      renderTierCard(b3.tier_decision || null);
      document.getElementById('b3EventBanner').textContent = b3.event_banner || '';
      const toneBorder = {
        emerald: 'border-emerald-500/40 bg-emerald-950/15',
        sky: 'border-[#38bdf8]/40 bg-sky-950/15',
        rose: 'border-rose-500/40 bg-rose-950/15'
      };
      const toneBadge = {
        emerald: 'bg-emerald-500/20 text-emerald-300',
        sky: 'bg-[#38bdf8]/20 text-[#38bdf8]',
        rose: 'bg-rose-500/20 text-rose-300'
      };

      document.getElementById('b3PayoffGrid').innerHTML = (b3.payoff_matrix || []).map(p => `
        <div class="rounded-xl border p-4 flex flex-col justify-between space-y-3 ${toneBorder[p.tone] || toneBorder.sky}">
          <div class="space-y-2">
            <div class="flex items-start justify-between gap-2">
              <h3 class="text-xs sm:text-sm font-extrabold text-white leading-snug">${escapeHtml(p.scenario)}</h3>
              <span class="shrink-0 rounded px-2 py-0.5 font-mono-num text-xs font-extrabold ${toneBadge[p.tone] || toneBadge.sky}">${p.prob_pct}%</span>
            </div>
            <p class="text-xs text-slate-300 leading-relaxed"><strong class="text-slate-100">預期盤面反應：</strong>${escapeHtml(p.market_reaction)}</p>
          </div>
          <div class="rounded-lg border border-slate-700/80 bg-[#090e1a]/90 p-3 text-xs text-slate-100 leading-relaxed">
            <strong class="text-amber-300">事前寫死指令：</strong>${escapeHtml(p.execution_order)}
          </div>
        </div>
      `).join('');

      const ht = b3.hard_triggers || {};
      document.getElementById('b3AddGatesList').innerHTML = (ht.add_risk_gates || []).map(g => `
        <div class="rounded-lg border border-[#1e293b] bg-[#111827]/90 p-3 space-y-1">
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-white">${escapeHtml(g.indicator)}</span>
            <span class="rounded px-2 py-0.5 font-mono-num text-[10px] font-bold ${g.met ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-400'}">${g.met == null ? '待確認' : (g.met ? '✓ 已觸發' : '未觸發')}</span>
          </div>
          <div class="text-xs text-emerald-300 font-semibold">條件：${escapeHtml(g.rule)}</div>
          <div class="flex flex-wrap justify-between text-[11px] font-mono-num text-slate-400 pt-0.5">
            <span>當前：${escapeHtml(g.current)}</span>
            <span class="text-amber-300">${escapeHtml(g.distance)}</span>
          </div>
        </div>
      `).join('');

      document.getElementById('b3StopGatesList').innerHTML = (ht.stop_hedge_gates || []).map(g => `
        <div class="rounded-lg border border-[#1e293b] bg-[#111827]/90 p-3 space-y-1">
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-white">${escapeHtml(g.indicator)}</span>
            <span class="rounded px-2 py-0.5 font-mono-num text-[10px] font-bold ${g.triggered ? 'bg-rose-500/25 text-rose-300' : 'bg-amber-500/15 text-amber-300'}">${g.triggered ? '⚠ 已觸發避險' : '監控中'}</span>
          </div>
          <div class="text-xs text-rose-300 font-semibold">紅線：${escapeHtml(g.rule)}</div>
          <div class="flex flex-wrap justify-between text-[11px] font-mono-num text-slate-400 pt-0.5">
            <span>當前：${escapeHtml(g.current)}</span>
            <span class="text-rose-300">${escapeHtml(g.distance)}</span>
          </div>
        </div>
      `).join('');
    }

    function renderBlock4(pairs, md = null) {
      const b4Meta = (md && md.block4_meta) || {};
      const unmetGates = b4Meta.unmet_regime_gates;
      const factorList = b4Meta.pair_factors || [];
      document.getElementById('b4PairsCards').innerHTML = pairs.map((p, idx) => {
        const factorTag = factorList[idx] || '';
        const hasBand = p.anchor_entry != null;
        const legacyLock = unmetGates != null && unmetGates > 0
          ? `觀察中（缺 ${unmetGates} 項 Block 03 結構門檻）`
          : (p.execution_mode === 'CONDITIONAL_LIMIT' ? '條件限價' : p.execution_mode === 'WATCHLIST_ONLY' ? '僅觀察' : (p.execution_mode || ''));
        const lockLabel = hasBand ? (p.action_status || '') : legacyLock;
        return `
        <div class="rounded-xl border border-[#1e293b] bg-[#090e1a]/90 p-4 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="rounded bg-[#38bdf8]/15 px-2 py-0.5 font-mono-num text-[10px] font-extrabold text-[#38bdf8]">${escapeHtml(p.id)}</span>
              ${factorTag ? `<span class="rounded border border-teal-500/35 bg-teal-500/10 px-2 py-0.5 text-[10px] font-bold text-teal-300">${escapeHtml(factorTag)}</span>` : ''}
              <h3 class="text-xs sm:text-sm font-extrabold text-white">${escapeHtml(p.title)}</h3>
            </div>
            <span class="font-mono-num text-xs font-extrabold ${p.chg_20d_pct >= 0 ? 'text-emerald-400' : 'text-amber-300'}">
              收盤比值 ${Number.isFinite(p.current_ratio) ? p.current_ratio.toFixed(4) + 'x' : '—'}｜20D 變動 ${Number.isFinite(p.chg_20d_pct) ? (p.chg_20d_pct >= 0 ? '+' : '') + p.chg_20d_pct + '%' : '—'}｜60D Z ${Number.isFinite(p.zscore_60d) ? (p.zscore_60d > 0 ? '+' : '') + p.zscore_60d + 'σ' : '—'}
            </span>
          </div>
          ${lockLabel ? `<div class="pair-status-bar"><span class="pair-badge ${hasBand ? (p.status_css || 'is-muted') : 'is-amber'}">${escapeHtml(lockLabel)}</span>${hasBand && p.lock_sub ? `<span class="pair-lock-sub">${escapeHtml(p.lock_sub)}</span>` : ''}</div>` : ''}
          ${p.entry_ratio != null ? `
          <div class="pair-metrics">
            <div><span>${hasBand ? '進場區間' : '計畫進場'}</span><strong class="text-sky-300">${hasBand ? Number(p.entry_low).toFixed(3) + 'x – ' + Number(p.entry_high).toFixed(3) + 'x' : Number(p.entry_ratio).toFixed(4) + 'x'}</strong></div>
            <div><span>${hasBand ? '錨點 → 目標' : '目標'}</span><strong class="text-emerald-400">${hasBand ? Number(p.anchor_entry).toFixed(3) + 'x → ' + Number(p.target_ratio).toFixed(3) + 'x' : Number(p.target_ratio).toFixed(3) + 'x'}</strong></div>
            <div><span>失效停損</span><strong class="text-rose-400">${Number(p.stop_ratio).toFixed(3)}x</strong></div>
            <div><span>${hasBand ? '錨點 R/R' : '計畫 R/R'}</span><strong class="text-amber-300">${Number(p.reward_risk_ratio).toFixed(2)}x</strong></div>
          </div>` : ''}
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
            <div class="rounded-lg border border-emerald-500/25 bg-emerald-950/20 px-3 py-2">
              <span class="text-[10px] font-bold text-emerald-400">LONG 多方腿</span>
              <div class="font-bold text-white mt-0.5">${escapeHtml(p.long_leg)}</div>
            </div>
            <div class="rounded-lg border border-rose-500/25 bg-rose-950/20 px-3 py-2">
              <span class="text-[10px] font-bold text-rose-400">SHORT / AVOID 對沖腿</span>
              <div class="font-bold text-white mt-0.5">${escapeHtml(p.short_leg)}</div>
            </div>
          </div>
          <p class="text-xs text-slate-300 leading-relaxed"><strong class="text-slate-100">基本面穿透優勢：</strong>${escapeHtml(p.fundamental_edge)}</p>
          <details class="rounded-lg border border-slate-800/80 bg-[#111827]/70 px-3 py-1.5 text-xs">
            <summary class="cursor-pointer font-bold text-[#38bdf8] select-none">▸ 展開進場倉位結構與散戶替代方案</summary>
            <p class="mt-1.5 text-sky-200/90 leading-relaxed">${escapeHtml(p.trade_execution)}</p>
          </details>
          <div class="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-2 text-[11px] font-mono-num">
            <span class="text-emerald-300">目標損益比：${escapeHtml(p.reward_risk)}</span>
            <span class="text-rose-300">失效停損線：${escapeHtml(p.hard_invalidation)}</span>
          </div>
        </div>
      `;
      }).join('');

      // Render 20D base-100 chart
      if (!pairs.length) {
        document.getElementById('b4PairsCards').textContent = currentData.handoff?.reduce_only
          ? '只減不加，禁止新開多單。' : '本日無可執行配對。';
      }
      if (pairsChart) { pairsChart.destroy(); pairsChart = null; }
      const canvas = document.getElementById('pairsSparkChart');
      if (!canvas || !pairs.length || typeof Chart === 'undefined') return;
      const maxLen = Math.max(...pairs.map(p => (p.sparkline_20d || []).length));
      const labels = Array.from({ length: maxLen }, (_, i) => `T-${maxLen - 1 - i === 0 ? 'Now' : maxLen - 1 - i}`);
      const palette = ['#38bdf8', '#10b981', '#f59e0b'];

      pairsChart = new Chart(canvas.getContext('2d'), {
        type: 'line',
        data: {
          labels,
          datasets: pairs.map((p, idx) => {
            const raw = p.sparkline_20d || [];
            const base = raw[0] || 1;
            return {
              label: p.id,
              data: raw.map(v => Number(((v / base) * 100).toFixed(2))),
              borderColor: palette[idx % palette.length],
              backgroundColor: 'transparent',
              borderWidth: 2.2,
              pointRadius: 2,
              tension: 0.25
            };
          })
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          interaction: { mode: 'index', intersect: false },
          plugins: { legend: { position: 'top', labels: { color: '#cbd5e1', font: { size: 11 } } } },
          scales: {
            x: { ticks: { color: '#64748b', font: { size: 10 } }, grid: { color: '#1e293b' } },
            y: { ticks: { color: '#94a3b8', font: { size: 10 } }, grid: { color: '#1e293b' } }
          }
        }
      });
      requestAnimationFrame(() => { if (pairsChart) pairsChart.resize(); });
    }

    function renderAppendices(data) {
      // Appendix A: Taiwan Raw Spot/Futures & Catalysts
      const sf = (data.taiwan_market_and_bottom_checklist || {}).spot_and_futures || {};
      const twItems = [
        { k: '上市成交額', v: fmtTwdYi(sf, 'twse_turnover') },
        { k: '上櫃成交額', v: fmtTwdYi(sf, 'tpex_turnover') },
        { k: '上市外資買賣超', v: fmtTwdYi(sf, 'twse_foreign_net', true) },
        { k: sf.institution_revision ? '上市三大法人（初報）' : '上市三大法人', v: fmtTwdYi(sf, 'twse_inst_net', true) },
        { k: '上市自營避險', v: fmtTwdYi(sf, 'twse_dealer_hedge', true) },
        { k: '上櫃外資買賣超', v: fmtTwdYi(sf, 'tpex_foreign_net', true) },
        { k: '上市融資變動', v: fmtTwdYi(sf, 'margin_balance_chg', true) },
        { k: '台指日盤價差', v: sf.txf_day_spread != null ? `${sf.txf_day_spread > 0 ? '+' : ''}${sf.txf_day_spread} 點` : NULL_BADGE },
        { k: '外資期貨淨未平倉', v: sf.foreign_txf_net_oi != null ? `${sf.foreign_txf_net_oi.toLocaleString()} 口` : NULL_BADGE },
        { k: '全市場 TX 總未平倉', v: sf.total_txf_oi != null ? `${sf.total_txf_oi.toLocaleString()} 口` : NULL_BADGE },
        { k: '選擇權 P/C (OI)', v: sf.options_pc_ratio_oi_pct != null ? `${sf.options_pc_ratio_oi_pct}%` : NULL_BADGE },
        { k: 'USD/TWD 收盤', v: sf.usd_twd_close != null ? `${Number(sf.usd_twd_close).toFixed(3)}` : NULL_BADGE }
      ];
      const rollover = sf.foreign_txf_rollover;
      if (rollover) {
        for (const field of ['expiring','next']) {
          const net = rollover[field + '_net_oi'];
          twItems.push({k: (rollover[field + '_contract'] || '分月') + ' 外資淨部位',
            v: Number.isInteger(net) ? net.toLocaleString('en-US') + ' 口' : '缺分月資料，待確認'});
        }
      }
      document.getElementById('appTwKpiGrid').innerHTML = twItems.map(i => `
        <div class="rounded-lg border border-[#1e293b] bg-[#090e1a] p-2.5">
          <div class="text-[10px] text-slate-400">${escapeHtml(i.k)}</div>
          <div class="font-mono-num text-xs font-extrabold text-white mt-0.5">${i.v}</div>
        </div>
      `).join('');
      document.getElementById('appTwNote').textContent = sf.note || '—';

      const cats = (data.commodities_sentiment_and_scenarios || {}).catalysts_calendar || [];
      document.getElementById('appCatalystsGrid').innerHTML = cats.map(c => `
        <div class="rounded-lg border border-[#1e293b] bg-[#090e1a] p-2.5 text-xs space-y-0.5">
          <div class="flex items-center gap-2">
            <span class="font-mono-num text-[11px] font-bold text-[#38bdf8]">${escapeHtml(c.date)}</span>
            <span class="font-bold text-white">${escapeHtml(c.event)}</span>
          </div>
          <p class="text-[11px] text-slate-400">${escapeHtml(c.threshold)}</p>
        </div>
      `).join('');

      // Appendix B: Fed & 25 Assets
      const fed = (data.cross_assets_and_macro || {}).fed_policy || {};
      document.getElementById('appFedSummary').innerHTML = `
        <strong>Fed 利率區間：</strong><span class="font-mono-num text-[#38bdf8]">${escapeHtml(fed.current_rate_range || '—')}</span>（EFFR ${escapeHtml(String(fed.effective_ffr ?? '—'))}%）｜
        <strong>下次會議：</strong>${escapeHtml(fed.next_meeting_date || '—')}
      `;
      renderAssetRows();
    }

    function renderAssetRows() {
      const q = (document.getElementById('assetSearchInput').value || '').trim().toLowerCase();
      const assets = ((currentData.cross_assets_and_macro || {}).assets || []).filter(a => {
        if (!q) return true;
        return `${a.category} ${a.name} ${a.range_note}`.toLowerCase().includes(q);
      });
      document.getElementById('assetTableBody').innerHTML = assets.map(a => {
        const chg = String(a.daily_chg || '');
        const chgCls = chg.startsWith('+') ? 'text-emerald-400' : (chg.startsWith('-') ? 'text-rose-400' : 'text-slate-300');
        return `
          <tr class="hover:bg-[#1e293b]/40">
            <td class="px-3 py-2 text-slate-400 whitespace-nowrap">${escapeHtml(a.category)}</td>
            <td class="px-3 py-2 font-bold text-white whitespace-nowrap">${escapeHtml(a.name)}</td>
            <td class="px-3 py-2 text-right font-mono-num font-bold text-slate-100 whitespace-nowrap">${fmtAssetClose(a)}</td>
            <td class="px-3 py-2 text-right font-mono-num whitespace-nowrap ${chgCls}">${escapeHtml(chg)}</td>
            <td class="px-3 py-2 text-slate-300">${escapeHtml(a.range_note || '')}</td>
          </tr>
        `;
      }).join('');
    }

    // =========================================================================
    // 4. DATA SYNC & HISTORICAL SWITCHER
    // =========================================================================
    function updateDateSelectorUI(selectedDate) {
      const sel = document.getElementById('dateSelect');
      sel.innerHTML = availableDates.map((d, idx) =>
        `<option value="${escapeHtml(d)}" class="bg-[#111827]" ${d === selectedDate ? 'selected' : ''}>${escapeHtml(d)}${idx === 0 ? ' (最新)' : ''}</option>`
      ).join('');
      const idx = availableDates.indexOf(selectedDate);
      document.getElementById('btnPrevDate').disabled = idx < 0 || idx >= availableDates.length - 1;
      document.getElementById('btnNextDate').disabled = idx <= 0;
    }

    async function loadDateJson(dateStr, isInitial = false) {
      const icon = document.getElementById('refreshIcon');
      icon.classList.add('animate-spin');
      const dataPrefix = IS_ARCHIVE_PAGE ? '../data' : './data';
      try {
        const resp = await fetch(`${dataPrefix}/${dateStr}.json?t=${Date.now()}`, { cache: 'no-store' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const json = await resp.json();
        const loadedDate = (json.meta && json.meta.date) || dateStr;
        if (!availableDates.includes(loadedDate)) {
          availableDates = [loadedDate, ...availableDates].sort((a, b) => b.localeCompare(a));
        }
        renderAll(json);
        updateDateSelectorUI(loadedDate);
        setSyncBadge('online', loadedDate);
        if (!isInitial) showToast(`已載入 ${loadedDate} 晨報資料`, 'emerald');
      } catch (err) {
        renderAll(structuredClone(DEFAULT_DATA));
        updateDateSelectorUI(DEFAULT_DATA.meta.date);
        setSyncBadge('fallback', DEFAULT_DATA.meta.date);
        if (!isInitial) showToast(`使用內建 ${DEFAULT_DATA.meta.date} 基準資料`, 'amber');
      } finally {
        icon.classList.remove('animate-spin');
      }
    }

    async function initDataSync() {
      renderAll(structuredClone(DEFAULT_DATA));
      updateDateSelectorUI(DEFAULT_DATA.meta.date);
      if (IS_ARCHIVE_PAGE) return; // Frozen archive snapshot stays deterministic on its built-in date unless user switches
      try {
        const mResp = await fetch(`./data/manifest.json?t=${Date.now()}`, { cache: 'no-store' });
        if (mResp.ok) {
          const manifest = await mResp.json();
          if (Array.isArray(manifest.dates) && manifest.dates.length) {
            availableDates = manifest.dates;
          }
          const target = new URLSearchParams(window.location.search).get('date') || manifest.latest || DEFAULT_DATA.meta.date;
          await loadDateJson(target, true);
        }
      } catch (_) {
        // Offline / file:// seamless fallback to built-in DEFAULT_DATA
      }
    }

    // Event bindings
    document.querySelectorAll('.z-filter-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        zFilter = btn.dataset.zfilter;
        document.querySelectorAll('.z-filter-btn').forEach(b => {
          const active = b.dataset.zfilter === zFilter;
          b.className = active
            ? 'z-filter-btn rounded-lg border border-[#38bdf8] bg-[#38bdf8]/15 px-3 py-1 font-bold text-[#38bdf8]'
            : 'z-filter-btn rounded-lg border border-[#334155] bg-[#090e1a] px-3 py-1 font-semibold text-slate-300 hover:text-white';
        });
        const tv2 = currentData.tactical_v2 || synthesizeV2FromLegacyV1(currentData);
        renderBlock1(tv2.block1_anomalies_and_zscores || {});
      });
    });

    document.getElementById('assetSearchInput').addEventListener('input', renderAssetRows);
    document.getElementById('dateSelect').addEventListener('change', e => loadDateJson(e.target.value));
    document.getElementById('btnPrevDate').addEventListener('click', () => {
      const idx = availableDates.indexOf(currentData.meta.date);
      if (idx >= 0 && idx < availableDates.length - 1) loadDateJson(availableDates[idx + 1]);
    });
    document.getElementById('btnNextDate').addEventListener('click', () => {
      const idx = availableDates.indexOf(currentData.meta.date);
      if (idx > 0) loadDateJson(availableDates[idx - 1]);
    });
    document.getElementById('btnRefreshData').addEventListener('click', () => loadDateJson(currentData.meta.date || DEFAULT_DATA.meta.date));

    // JSON Modal
    document.getElementById('btnOpenJsonModal').addEventListener('click', () => document.getElementById('jsonModal').classList.remove('hidden'));
    document.getElementById('btnCloseJsonModal').addEventListener('click', () => document.getElementById('jsonModal').classList.add('hidden'));
    document.getElementById('btnResetDefault').addEventListener('click', () => {
      renderAll(structuredClone(DEFAULT_DATA));
      setSyncBadge('fallback', DEFAULT_DATA.meta.date);
      document.getElementById('jsonModal').classList.add('hidden');
      showToast(`已還原內建 ${DEFAULT_DATA.meta.date} 資料`, 'sky');
    });
    document.getElementById('btnApplyJson').addEventListener('click', () => {
      try {
        const parsed = JSON.parse(document.getElementById('jsonInputArea').value);
        renderAll(parsed);
        setSyncBadge('manual', (parsed.meta && parsed.meta.date) || 'Custom');
        document.getElementById('jsonModal').classList.add('hidden');
        showToast('已套用自訂 JSON', 'emerald');
      } catch (e) {
        showToast('JSON 語法錯誤：' + e.message, 'rose');
      }
    });

    initDataSync();
  </script>
</body>
</html>
"""


def build_html_for_date(date_str: str = "2026-12-15"):
    from validate_brief import audit_attempt
    if date_str >= "2026-12-15":
        if json.loads((ROOT / "data/manifest.json").read_text(encoding="utf-8"))["latest"] != date_str:
            raise ValueError("refusing to replace latest HTML with an older edition")
        errors = audit_attempt()
        if errors:
            raise ValueError(errors)
    data_path = ROOT / "data" / f"{date_str}.json"
    data = json.loads(data_path.read_text(encoding="utf-8"))
    home, archive = render_pages(data)
    (ROOT / "index.html").write_text(home, encoding="utf-8")
    (ROOT / "archive" / (date_str.replace("-", "")+".html")).write_text(archive, encoding="utf-8")
    print(f"BUILT index.html and archive/{date_str.replace('-','')}.html (Buy-Side Tactical v2.0)")


def render_pages(data, *, weekly="20261219.html"):
    """Render the same dashboard in memory without triggering another QA or publish attempt."""
    meta = data["meta"]
    date_str = meta["date"]
    json_str = json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")
    indented_json = "\n".join("    " + line if i > 0 else line for i, line in enumerate(json_str.splitlines()))
    slash_date = date_str.replace("-", "/")

    def fill(is_archive: bool) -> str:
        out = TEMPLATE
        out = out.replace("__ANCHOR_STATUS__",escape(data.get("handoff",{}).get("status","")))
        warnings = data.get("qa_summary",{}).get("warnings",[])
        hooks = data.get("audit_hooks") or {}
        correction = meta.get("revision",{}).get("mode") == "RETROSPECTIVE_CORRECTION"
        verified = not correction and hooks.get("mode")=="FORWARD" and hooks.get("date")==date_str
        badge = data.get("qa_summary",{}).get("confidence_badge") if verified else None
        qa_text = {"PASSED":"QA 檢核通過 ✓", "LOW_CONFIDENCE":f"低信心 LOW_CONFIDENCE · {len(warnings)} 項警告"}
        out = out.replace("__QA_COLOR__", "#34d399" if badge=="PASSED" else "#fcd34d")
        unsealed = "回溯修訂 · 未封存，不計入績效" if correction else "未封存，暫不計績效"
        out = out.replace("__QA_TEXT__", qa_text.get(badge,unsealed))
        out = out.replace("__DATE__", date_str)
        out = out.replace("__CUTOFF__", meta["cutoff_taipei"])
        out = out.replace("__US_DATE__", meta["us_trade_date"])
        out = out.replace("__TW_DATE__", meta["tw_trade_date"])
        out = out.replace("__NIGHT_DATE__", meta["night_futures_official_date"])
        out = out.replace("__DEFAULT_DATA_JSON__", indented_json)
        out = out.replace("__IS_ARCHIVE_BOOL__", "true" if is_archive else "false")
        if is_archive:
            out = out.replace("__BADGE_BG__", "#78350f")
            out = out.replace("__BADGE_FG__", "#fde68a")
            out = out.replace("__NAV_BADGE__", "歷史存檔")
            out = out.replace("__NAV_STATUS__", f"檢視日期：{slash_date}（v2.2 買方戰術版）")
            out = out.replace("__WEEKLY_HREF__", "./weekly/20261212.html")
            out = out.replace(
                "__NAV_ACTIONS__",
                '<a href="./weekly/20261212.html" class="ares-nav-btn ares-nav-weekly">深度策略週報</a>'
                '<a href="./" class="ares-nav-btn ares-nav-secondary">歷史存檔目錄</a>'
                '<a href="../" class="ares-nav-btn ares-nav-primary">返回最新一期 →</a>'
            )
        else:
            out = out.replace("__BADGE_BG__", "#064e3b")
            out = out.replace("__BADGE_FG__", "#6ee7b7")
            out = out.replace("__NAV_BADGE__", "最新一期")
            out = out.replace("__NAV_STATUS__", f"{slash_date} 晨報（更新於 08:30・買方戰術 v2.2）")
            out = out.replace("__WEEKLY_HREF__", "archive/weekly/20261212.html")
            out = out.replace(
                "__NAV_ACTIONS__",
                '<a href="archive/weekly/20261212.html" class="ares-nav-btn ares-nav-weekly">深度策略週報</a>'
                '<a href="archive/" class="ares-nav-btn ares-nav-primary">歷史存檔目錄 →</a>'
            )
        return out.replace("weekly/20261212.html", "weekly/"+weekly)

    return fill(False), fill(True)


if __name__ == "__main__":
    import sys
    build_html_for_date(sys.argv[1] if len(sys.argv) > 1 else
                        json.loads((ROOT / "data/manifest.json").read_text(encoding="utf-8"))["latest"])
