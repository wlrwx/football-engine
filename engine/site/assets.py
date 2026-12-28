"""站点公共样式与交互脚本资产（支持外置内容哈希缓存 + 暗黑模式 + 串关计算器 2.0）。"""
from __future__ import annotations

import hashlib
from pathlib import Path

THEME_TOKENS_CSS = """
:root {
  --bg:#f8fafc; --surface:#ffffff; --card:var(--surface); --surface2:#f1f5f9; --surface3:#e2e8f0;
  --border:#e2e8f0; --border-light:#cbd5e1;
  --text:#0f172a; --text-secondary:#475569; --dim:#94a3b8;
  --blue:#2563eb; --red:#be123c; --green:#15803d; --amber:#b45309; --cyan:#0e7490;
  --purple:#6d28d9; --teal:#0f766e;
  --blue-dim:rgba(37,99,235,.08); --red-dim:rgba(190,18,60,.08);
  --green-dim:rgba(21,128,61,.09); --amber-dim:rgba(180,83,9,.09);
  --purple-dim:rgba(109,40,217,.08);
  --radius:12px; --radius-sm:8px;
  --shadow:0 1px 2px rgba(15,23,42,.04);
  --shadow-lift:0 6px 20px rgba(15,23,42,.10);
  --transition:all .15s ease;
}
[data-theme="dark"] {
  --bg:#0b1120; --surface:#111827; --card:var(--surface); --surface2:#1e293b; --surface3:#334155;
  --border:#1f2937; --border-light:#374151;
  --text:#f1f5f9; --text-secondary:#cbd5e1; --dim:#94a3b8;
  --blue:#60a5fa; --red:#fb7185; --green:#4ade80; --amber:#fbbf24; --cyan:#22d3ee;
  --purple:#c084fc; --teal:#2dd4bf;
  --blue-dim:rgba(96,165,250,.14); --red-dim:rgba(251,113,133,.14);
  --green-dim:rgba(74,222,128,.14); --amber-dim:rgba(251,191,36,.14);
  --purple-dim:rgba(192,132,252,.14);
  --shadow:0 1px 3px rgba(0,0,0,.35);
  --shadow-lift:0 8px 24px rgba(0,0,0,.55);
}
""".strip()

DAILY_STYLES_CSS = """
* { margin:0; padding:0; box-sizing:border-box; }
html { scroll-behavior:smooth; }
body {
  font-family:-apple-system,BlinkMacSystemFont,'Inter','Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;
  background:var(--bg); color:var(--text); line-height:1.55;
  -webkit-font-smoothing:antialiased; -moz-osx-font-smoothing:grayscale;
}
.tabular, table, .m-meta, .m-team-stat, .m-p-val, .m-p-odds, .sum-val, .ti-odds, .ob-val {
  font-variant-numeric:tabular-nums;
}
a { color:var(--blue); text-decoration:none; }
a:hover { text-decoration:underline; }
.page { max-width:1060px; margin:0 auto; padding:0 16px 64px; }

/* ===== STICKY TOPBAR ===== */
.topbar {
  position:sticky; top:0; z-index:60;
  display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;
  padding:11px 16px; margin-left:-16px; margin-right:-16px; margin-bottom:12px;
  background:var(--surface); box-shadow:0 1px 3px rgba(15,23,42,.08);
  border-bottom:1px solid var(--border);
}
.brand { display:flex; align-items:center; gap:8px; }
.brand h1 { font-size:1.05rem; font-weight:800; letter-spacing:-0.02em; color:var(--text); }
.brand .date-pill {
  font-size:0.72rem; font-weight:600; color:var(--text-secondary);
  background:var(--surface2); border:1px solid var(--border); border-radius:6px; padding:2px 8px;
  font-variant-numeric:tabular-nums;
}
.seg-tabs {
  display:inline-flex; gap:2px; padding:3px;
  background:var(--surface2); border:1px solid var(--border); border-radius:10px;
}
.page-tab-btn {
  padding:6px 14px; border:none; border-radius:7px; background:transparent;
  color:var(--text-secondary); font-size:0.8rem; font-weight:600; cursor:pointer;
  transition:var(--transition); font-family:inherit;
}
.page-tab-btn:hover { color:var(--text); }
.page-tab-btn.active { background:var(--surface); color:var(--text); font-weight:700; box-shadow:var(--shadow); }
.page-tab-panel { display:none; }
.page-tab-panel.active { display:block; }
.topbar-right { display:flex; align-items:center; gap:7px; flex-wrap:wrap; }
.nav-link, .icon-btn {
  color:var(--text-secondary); font-size:0.74rem; font-weight:600;
  padding:6px 11px; border:1px solid var(--border); border-radius:8px; background:var(--surface);
  transition:var(--transition); white-space:nowrap; display:inline-flex; align-items:center; gap:4px;
  cursor:pointer; font-family:inherit;
}
.nav-link:hover, .icon-btn:hover { color:var(--blue); border-color:var(--blue); text-decoration:none; }
.badge {
  display:inline-flex; align-items:center; gap:5px; padding:5px 10px;
  border-radius:8px; font-size:0.68rem; font-weight:700;
}
.badge::before { content:''; width:6px; height:6px; border-radius:50%; }
.badge.ok { background:var(--green-dim); color:var(--green); border:1px solid rgba(21,128,61,.25); }
.badge.ok::before { background:var(--green); }
.badge.warn { background:var(--amber-dim); color:var(--amber); border:1px solid rgba(180,83,9,.25); }
.badge.warn::before { background:var(--amber); }

/* ===== DATE NAV ===== */
.date-nav { display:flex; align-items:center; gap:6px; margin-bottom:14px; }
.date-nav-scroll { flex:1; display:flex; gap:5px; overflow-x:auto; -webkit-overflow-scrolling:touch; scrollbar-width:none; }
.date-nav-scroll::-webkit-scrollbar { display:none; }
.date-btn {
  padding:4px 11px; border-radius:7px; font-size:0.74rem; font-weight:600;
  color:var(--text-secondary); background:var(--surface); border:1px solid var(--border);
  text-decoration:none; white-space:nowrap; transition:var(--transition); font-variant-numeric:tabular-nums;
}
.date-btn:hover { border-color:var(--blue); color:var(--blue); text-decoration:none; }
.date-btn.active { color:var(--surface); background:var(--text); border-color:var(--text); }
.date-btn.active:hover { color:var(--surface); }
.date-jump {
  display:inline-flex; align-items:center; justify-content:center;
  background:var(--surface); border:1px solid var(--border); border-radius:7px;
  width:30px; height:28px; cursor:pointer; font-size:0.8rem; flex:none;
}
.date-jump:hover { border-color:var(--blue); }
.date-jump input { position:absolute; width:1px; height:1px; opacity:0; border:none; padding:0; pointer-events:none; }
.date-all { position:relative; display:inline-block; }
.date-all > summary { list-style:none; cursor:pointer; display:inline-flex; align-items:center; }
.date-all > summary::-webkit-details-marker { display:none; }
.date-all[open] > summary { background:var(--text); border-color:var(--text); color:var(--surface); }
.date-all-panel {
  position:absolute; z-index:70; top:calc(100% + 6px); right:0;
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  box-shadow:var(--shadow-lift); padding:12px 14px; max-height:65vh; overflow-y:auto;
  width:max-content; max-width:88vw;
}
.dam-month { margin-bottom:10px; }
.dam-month:last-child { margin-bottom:0; }
.dam-label { font-size:0.68rem; color:var(--dim); font-weight:700; margin-bottom:4px; }
.dam-links { display:flex; flex-wrap:wrap; gap:5px; }

/* ===== SUMMARY STRIP ===== */
.summary-wrap {
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  box-shadow:var(--shadow); overflow:hidden; margin-bottom:16px;
}
.summary-strip { display:grid; grid-template-columns:repeat(5, minmax(0, 1fr)); }
.sum-cell { padding:13px 15px; border-right:1px solid var(--border); min-width:0; }
.sum-cell:last-child { border-right:none; }
.sum-label { font-size:0.68rem; color:var(--dim); font-weight:600; }
.sum-val { font-size:1.25rem; font-weight:800; margin-top:3px; letter-spacing:-0.02em; }
.sum-sub { font-size:0.68rem; color:var(--text-secondary); margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.summary-foot {
  display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;
  padding:8px 15px; border-top:1px solid var(--border); background:var(--surface2);
  font-size:0.72rem; color:var(--text-secondary);
}
.bb-tickets { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
.bb-ticket { font-size:0.7rem; background:var(--surface); border:1px solid var(--border); border-radius:6px; padding:2px 8px; display:inline-flex; gap:6px; align-items:center; }
.bb-tag { font-weight:700; }
.bb-tag.stable { color:var(--green); }
.bb-tag.value { color:var(--blue); }
.bb-tag.lottery { color:var(--purple); }
.bb-n { color:var(--dim); }
.bb-empty { font-size:0.74rem; color:var(--text-secondary); }
.green { color:var(--green); } .amber { color:var(--amber); } .red { color:var(--red); } .blue { color:var(--blue); }

/* ===== FOCUS RADAR STRIP (CLICKABLE) ===== */
.focus-strip {
  display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:10px;
  margin:0 0 14px;
}
.focus-col {
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm);
  padding:10px 12px; box-shadow:var(--shadow); display:flex; flex-direction:column; gap:4px;
  border-top:2px solid var(--blue); transition:var(--transition); text-align:left; font-family:inherit;
}
.focus-col.clickable { cursor:pointer; }
.focus-col.clickable:hover { transform:translateY(-1px); box-shadow:var(--shadow-lift); border-color:var(--blue); }
.focus-col.focus-ev { border-top-color:var(--green); }
.focus-col.focus-stable { border-top-color:var(--blue); }
.focus-col.focus-risk { border-top-color:var(--amber); }
.focus-kicker { font-size:0.64rem; font-weight:700; color:var(--dim); letter-spacing:0.03em; display:flex; justify-content:space-between; align-items:center; }
.focus-main { font-size:0.84rem; font-weight:800; color:var(--text); line-height:1.3; }
.focus-sub { font-size:0.68rem; color:var(--text-secondary); }

/* ===== SECTION TITLE, SEARCH & TOOLBAR ===== */
.section-head {
  display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap;
  margin:18px 0 10px;
}
.section-title {
  font-size:0.9rem; font-weight:700; margin:22px 0 10px; color:var(--text);
  display:flex; align-items:center; gap:8px; flex-wrap:wrap;
}
.section-head .section-title { margin:0; }
.section-title .st-note { font-size:0.72rem; color:var(--dim); font-weight:500; }
.league-nav { display:flex; flex-wrap:wrap; gap:5px; margin-bottom:10px; }
.league-btn {
  padding:4px 11px; border-radius:16px; font-size:0.72rem; font-weight:600;
  color:var(--text-secondary); background:var(--surface); border:1px solid var(--border);
  cursor:pointer; transition:var(--transition); white-space:nowrap; font-family:inherit;
}
.league-btn:hover { border-color:var(--blue); color:var(--blue); }
.league-btn.active { background:var(--text); border-color:var(--text); color:var(--surface); }
.league-btn .cnt { font-size:0.64rem; color:var(--dim); margin-left:4px; }
.league-btn.active .cnt { opacity:.75; color:var(--surface); }

.board-toolbar {
  display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;
  margin-bottom:10px;
}
.qf-group, .sort-group { display:flex; align-items:center; gap:5px; flex-wrap:wrap; }
.search-input {
  padding:5px 10px; border-radius:7px; border:1px solid var(--border); background:var(--surface);
  color:var(--text); font-size:0.74rem; font-family:inherit; min-width:165px; outline:none;
  transition:var(--transition);
}
.search-input:focus { border-color:var(--blue); box-shadow:0 0 0 2px var(--blue-dim); }
.qf-btn, .sort-btn {
  padding:4px 10px; border-radius:7px; font-size:0.72rem; font-weight:600;
  color:var(--text-secondary); background:var(--surface); border:1px solid var(--border);
  cursor:pointer; transition:var(--transition); font-family:inherit; display:inline-flex; align-items:center; gap:4px;
}
.qf-btn:hover, .sort-btn:hover { border-color:var(--blue); color:var(--blue); }
.qf-btn.active { background:var(--blue); color:#fff; border-color:var(--blue); }
.qf-btn.active .cnt { opacity:0.85; color:#fff; }
.sort-btn.active { background:var(--text); color:var(--surface); border-color:var(--text); }

/* ===== COMPACT MATCH BOARD ===== */
.match-board {
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  box-shadow:var(--shadow); overflow:hidden;
}
.match-board-head {
  display:grid; grid-template-columns:116px minmax(175px, 1.15fr) 268px minmax(185px, 1fr) 26px;
  gap:12px; align-items:center; padding:8px 16px;
  background:var(--surface2); border-bottom:1px solid var(--border);
  font-size:0.66rem; font-weight:700; color:var(--dim); letter-spacing:0.04em;
}
.league-section.hidden { display:none; }
.match { border-bottom:1px solid var(--border); transition:var(--transition); }
.league-section:last-child .match { border-bottom:none; }
.match.value-pick { border-left:3px solid var(--green); }
.match.flash-highlight { animation:flashBorder 1.6s ease; }
@keyframes flashBorder {
  0%, 100% { box-shadow:none; }
  25%, 70% { box-shadow:inset 0 0 0 2px var(--blue); background:var(--blue-dim); }
}
.match-header {
  display:grid; grid-template-columns:116px minmax(175px, 1.15fr) 268px minmax(185px, 1fr) 26px;
  gap:12px; align-items:center; padding:12px 16px; cursor:pointer; user-select:none;
}
.match-header:hover { background:var(--surface2); }
.match.expanded .match-header { background:var(--surface2); }

.m-meta { display:flex; flex-direction:column; gap:3px; min-width:0; }
.m-meta-top { display:flex; align-items:center; gap:5px; flex-wrap:wrap; }
.m-kickoff { font-size:0.78rem; font-weight:700; color:var(--text); }
.jc-no {
  font-size:0.64rem; font-weight:700; color:var(--text-secondary);
  background:var(--surface2); border:1px solid var(--border);
  border-radius:4px; padding:0 5px; line-height:1.5; white-space:nowrap;
}
.star-btn {
  border:none; background:none; cursor:pointer; font-size:0.82rem; color:var(--dim);
  padding:0 2px; line-height:1; transition:var(--transition);
}
.star-btn:hover, .star-btn.starred { color:var(--amber); transform:scale(1.12); }
.league-tag {
  font-size:0.68rem; color:var(--text-secondary); font-weight:500;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
}
.single-tag {
  font-size:0.6rem; font-weight:800; color:#fff; background:var(--red);
  border-radius:4px; padding:0 4px; line-height:1.45; white-space:nowrap;
}
.cutoff-tag {
  font-size:0.6rem; font-weight:700; color:var(--amber); background:var(--amber-dim);
  border:1px solid rgba(180,83,9,.22); border-radius:4px; padding:0 4px; line-height:1.4; white-space:nowrap;
}
.play-ev-pill {
  font-size:0.64rem; font-weight:700; color:var(--purple); background:var(--purple-dim);
  border-radius:4px; padding:1px 6px; white-space:nowrap;
}

.m-teams { display:flex; flex-direction:column; gap:3px; min-width:0; }
.m-team-row { display:flex; align-items:center; justify-content:space-between; gap:8px; min-width:0; }
.m-team-name {
  font-size:0.86rem; font-weight:600; color:var(--text);
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
  flex:1 1 auto; min-width:0;
}
.m-team-name.fav { font-weight:800; }
.m-team-stat { font-size:0.72rem; color:var(--dim); font-weight:600; flex-shrink:0; }
/* 完赛后比分固定在队名左侧，xG 保持原位（2026-12-28，替代原 m-team-stat.score 占位） */
.m-score-left { font-size:0.88rem; font-weight:800; color:var(--text); flex-shrink:0; min-width:1.4em; text-align:center; font-variant-numeric:tabular-nums; }

.m-probs { display:flex; flex-direction:column; gap:5px; min-width:0; }
.odd-row { display:grid; grid-template-columns:42px repeat(3, minmax(0, 1fr)); gap:4px; align-items:stretch; }
.mkt-tag {
  font-size:0.62rem; font-weight:700; color:var(--text-secondary); background:var(--surface2);
  border:1px solid var(--border); border-radius:5px;
  display:flex; align-items:center; justify-content:center; padding:0 2px; white-space:nowrap;
}
.mkt-tag.hhad { color:var(--purple); background:var(--purple-dim); border-color:rgba(109,40,217,.22); }
.odd-cell {
  display:flex; flex-direction:column; align-items:center; justify-content:center;
  padding:4px 3px; border-radius:6px; border:1px solid var(--border); background:var(--surface);
  cursor:pointer; transition:var(--transition); font-family:inherit; line-height:1.15; min-width:0;
}
.odd-cell:hover:not(:disabled) { border-color:var(--blue); background:var(--blue-dim); }
.odd-cell:disabled { opacity:0.45; cursor:default; }
.odd-cell .oc-p { font-size:0.72rem; font-weight:700; color:var(--text-secondary); }
.odd-cell .oc-o { font-size:0.66rem; color:var(--dim); margin-top:1px; font-variant-numeric:tabular-nums; }
.odd-cell.best { background:var(--surface2); border-color:var(--border-light); }
.odd-cell.best .oc-p { color:var(--text); font-weight:800; }
.odd-cell.best.home .oc-p { color:var(--blue); }
.odd-cell.best.away .oc-p { color:var(--red); }
.odd-cell.pos-ev { border-color:rgba(21,128,61,.45); background:var(--green-dim); }
.odd-cell.pos-ev .oc-o { color:var(--green); font-weight:700; }
.odd-cell.selected {
  background:var(--text); border-color:var(--text); color:var(--surface); box-shadow:var(--shadow);
}
.odd-cell.selected .oc-p, .odd-cell.selected .oc-o { color:var(--surface); font-weight:800; }

.prob-bar { display:flex; height:4px; border-radius:2px; overflow:hidden; background:var(--surface2); }
.prob-seg.h { background:var(--blue); }
.prob-seg.d { background:var(--dim); }
.prob-seg.a { background:var(--red); }

.m-pick { display:flex; flex-direction:column; gap:3px; min-width:0; }
.m-pick-top { display:flex; align-items:center; gap:5px; flex-wrap:wrap; }
.m-pick-sub {
  font-size:0.68rem; color:var(--dim); display:flex; align-items:center; gap:6px; flex-wrap:wrap;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
}
.provenance-inline { color:var(--text-secondary); }
.provenance-box { margin:8px 0 12px; padding:10px 12px; background:var(--surface); border:1px solid var(--border); border-radius:8px; }
.provenance-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; }
.provenance-grid > div { display:flex; flex-direction:column; gap:3px; min-width:0; }
.provenance-grid span { color:var(--dim); font-size:0.68rem; }
.provenance-grid strong { color:var(--text); font-size:0.82rem; }
.provenance-box p { margin:7px 0 0; color:var(--text-secondary); font-size:0.72rem; }
.pick-label { display:none; }
.pick-val {
  font-size:0.78rem; font-weight:700; padding:1px 7px; border-radius:5px; display:inline-block;
}
.pick-val.home { color:var(--blue); background:var(--blue-dim); }
.pick-val.draw { color:var(--text-secondary); background:var(--surface2); }
.pick-val.away { color:var(--red); background:var(--red-dim); }
.value-badge {
  font-size:0.64rem; font-weight:700; color:var(--green); background:var(--green-dim);
  padding:1px 6px; border-radius:4px; white-space:nowrap;
}
.status-pill { font-size:0.64rem; font-weight:600; padding:1px 6px; border-radius:4px; white-space:nowrap; }
.status-pill.forbid { background:var(--red-dim); color:var(--red); }
.status-pill.recover { background:var(--amber-dim); color:var(--amber); }
.ar-hit {
  display:inline-flex; align-items:center; justify-content:center;
  padding:0 5px; height:18px; border-radius:9px; font-size:0.66rem; font-weight:700;
}
.ar-hit.hit { background:var(--green-dim); color:var(--green); }
.ar-hit.miss { background:var(--red-dim); color:var(--red); }
.hcap-label {
  background:var(--purple-dim); color:var(--purple); padding:1px 5px; border-radius:4px; font-weight:600; font-size:0.68rem;
}
.pred-score { font-family:'SF Mono','Fira Code',monospace; font-size:0.68rem; color:var(--text-secondary); }
.risk-pill {
  font-size:0.64rem; font-weight:600; color:var(--amber); background:var(--amber-dim);
  border-radius:4px; padding:0 5px; cursor:help;
}
.m-chevron { color:var(--dim); font-size:0.78rem; text-align:right; transition:transform .15s; }
.match.expanded .m-chevron { transform:rotate(180deg); color:var(--text); }

/* ===== EXPANDED MATCH DETAIL DRAWER ===== */
.match-detail { display:none; border-top:1px solid var(--border); background:var(--bg); }
.match.expanded .match-detail { display:block; }
.tab-bar { display:flex; gap:18px; padding:0 16px; border-bottom:1px solid var(--border); background:var(--surface); }
.tab-btn {
  padding:9px 2px; font-size:0.76rem; font-weight:600; color:var(--dim);
  cursor:pointer; border:none; background:none; border-bottom:2px solid transparent;
  transition:var(--transition); font-family:inherit;
}
.tab-btn:hover { color:var(--text); }
.tab-btn.active { color:var(--blue); border-bottom-color:var(--blue); font-weight:700; }
.tab-content { display:none; padding:14px 16px; }
.tab-content.active { display:block; }

.risk-banner {
  background:var(--amber-dim); border:1px solid rgba(180,83,9,.22); border-radius:var(--radius-sm);
  padding:8px 12px; margin-bottom:10px; font-size:0.74rem; color:var(--text); line-height:1.5;
}
.signal-strip { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px; }
.info-chip {
  font-size:0.68rem; color:var(--text-secondary); background:var(--surface);
  border:1px solid var(--border); border-radius:5px; padding:2px 7px;
  display:inline-flex; align-items:center; gap:4px;
}
.info-chip b { color:var(--text); font-weight:600; }

/* ===== WATERFALL, SPARKLINE & 5x5 HEATMAP ===== */
.waterfall-card, .spark-card, .heatmap-wrap {
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm);
  padding:10px 12px; margin:10px 0 12px;
}
.wf-head, .spark-head, .hm-title {
  display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;
  font-size:0.7rem; font-weight:700; color:var(--text); margin-bottom:8px;
}
.wf-sub, .spark-meta, .hm-legend { font-size:0.66rem; font-weight:500; color:var(--dim); }
.wf-row { display:grid; grid-template-columns:150px 1fr 44px 54px; gap:8px; align-items:center; margin-bottom:5px; font-size:0.7rem; }
.wf-row:last-child { margin-bottom:0; }
.wf-label { color:var(--text-secondary); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.wf-track { height:12px; background:var(--surface2); border-radius:4px; overflow:hidden; }
.wf-bar { height:100%; border-radius:4px; transition:width .25s ease; }
.wf-bar.home { background:var(--blue); }
.wf-bar.draw { background:var(--amber); }
.wf-bar.away { background:var(--red); }
.wf-val { text-align:right; font-weight:700; color:var(--text); font-variant-numeric:tabular-nums; }
.wf-delta { text-align:right; font-size:0.66rem; font-weight:700; font-variant-numeric:tabular-nums; }
.wf-delta.pos { color:var(--green); }
.wf-delta.neg { color:var(--red); }
.wf-delta.flat, .wf-delta.base { color:var(--dim); font-weight:500; }

.spark-svg { display:block; width:100%; height:66px; }
.hm-legend i { display:inline-block; width:8px; height:8px; border-radius:2px; margin:0 2px 0 6px; vertical-align:middle; }
.hm-legend .lg-h { background:var(--blue); }
.hm-legend .lg-d { background:var(--dim); }
.hm-legend .lg-a { background:var(--red); }
.hm-grid { display:flex; flex-direction:column; gap:4px; }
.hm-row { display:grid; grid-template-columns:42px repeat(5, minmax(0, 1fr)); gap:4px; align-items:stretch; }
.hm-ax {
  font-size:0.66rem; font-weight:700; color:var(--dim); display:flex; align-items:center; justify-content:center;
  background:var(--surface2); border-radius:5px; padding:4px 2px;
}
.hm-cell {
  border-radius:6px; border:1px solid transparent; padding:5px 2px;
  display:flex; flex-direction:column; align-items:center; justify-content:center; min-height:38px;
  font-variant-numeric:tabular-nums;
}
.hm-cell.odd-cell { cursor:pointer; }
.hm-cell.odd-cell.pos-ev { box-shadow:inset 0 0 0 1.5px var(--green); }
.hm-cell.odd-cell.selected { box-shadow:inset 0 0 0 2px var(--text); outline:2px solid var(--amber); }
.hm-p { font-size:0.7rem; font-weight:700; line-height:1.1; }
.hm-o { font-size:0.6rem; opacity:0.9; margin-top:1px; }

.detail-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(260px, 1fr)); gap:12px; margin-top:10px; }
.card {
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  padding:14px 16px; margin-bottom:12px; box-shadow:var(--shadow);
}
table { width:100%; border-collapse:collapse; font-size:0.76rem; }
th { text-align:left; padding:7px 8px; color:var(--dim); font-weight:600; font-size:0.68rem; background:var(--surface2); border-bottom:1px solid var(--border); }
th:first-child { border-radius:6px 0 0 6px; }
th:last-child { border-radius:0 6px 6px 0; }
td { padding:7px 8px; border-bottom:1px solid var(--border); color:var(--text-secondary); vertical-align:middle; }
tr:last-child td { border-bottom:none; }

.model-table, .edge-table { width:100%; border-collapse:collapse; font-size:0.76rem; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); overflow:hidden; }
.model-table .src-label, .edge-table .src-label { color:var(--text); font-weight:600; white-space:nowrap; }
.prob-bar-cell { width:62%; }
.mini-bar { display:flex; height:18px; border-radius:4px; overflow:hidden; background:var(--surface2); }
.mini-bar > div { display:flex; align-items:center; justify-content:center; font-size:0.64rem; font-weight:700; color:#fff; min-width:22px; }
.mb-h { background:var(--blue); }
.mb-d { background:#64748b; }
.mb-a { background:#e11d48; }

.elo-row { display:flex; gap:8px; margin-top:10px; flex-wrap:wrap; }
.elo-chip { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:8px 12px; flex:1; min-width:90px; }
.elo-label { color:var(--dim); font-size:0.64rem; }
.elo-val { font-size:1rem; font-weight:800; margin-top:2px; }
.wilson-meter { margin-top:10px; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:8px 12px; }
.wilson-label { font-size:0.68rem; color:var(--dim); margin-bottom:5px; }
.wilson-track { height:7px; background:var(--surface2); border-radius:4px; overflow:hidden; }
.wilson-fill { height:100%; border-radius:4px; background:linear-gradient(90deg, var(--blue), var(--green)); }
.wilson-val { font-size:0.68rem; color:var(--text-secondary); margin-top:4px; }

.odds-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(120px, 1fr)); gap:8px; margin-bottom:10px; }
.odds-box { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:9px 11px; }
.ob-label { font-size:0.64rem; color:var(--dim); }
.ob-val { font-size:1rem; font-weight:700; margin-top:2px; }
.edge-table { margin-top:10px; }
.edge-pos { color:var(--green); font-weight:700; }
.edge-neg { color:var(--red); font-weight:600; }
.odds-meta-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(220px, 1fr)); gap:10px; margin-top:10px; }
.reverse-box, .same-odds-box { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:10px 12px; }
.reverse-box h5 { font-size:0.7rem; color:var(--amber); margin-bottom:6px; }
.same-odds-box h5 { font-size:0.7rem; color:var(--cyan); margin-bottom:6px; }
.reverse-row { display:flex; justify-content:space-between; font-size:0.72rem; padding:3px 0; border-bottom:1px dashed var(--border); }
.reverse-row:last-child { border-bottom:none; }
.reverse-row .rk { color:var(--dim); }

.scores-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(68px, 1fr)); gap:6px; margin-bottom:12px; }
.score-cell { background:var(--surface); border:1px solid var(--border); border-radius:6px; padding:6px 4px; text-align:center; }
.sc-score { font-size:0.8rem; font-weight:700; color:var(--text); }
.sc-prob { font-size:0.64rem; color:var(--dim); margin-top:1px; }
.sc-odd { font-size:0.64rem; color:var(--blue); font-weight:700; margin-top:1px; }
.score-cell.pos-ev { border-color:rgba(21,128,61,.45); background:var(--green-dim); }
.sc-ev-badge { font-size:0.58rem; font-weight:700; color:var(--green); margin-top:1px; }
.tag-ev {
  font-size:0.62rem; font-weight:700; color:var(--green); background:var(--green-dim);
  border-radius:4px; padding:0 5px; margin-left:6px; white-space:nowrap;
}
.goals-bars { margin:10px 0; }
.goal-bar-row, .xg-bar-row { display:flex; align-items:center; gap:8px; margin-bottom:6px; }
.goal-bar-label, .xg-bar-label { font-size:0.68rem; color:var(--text-secondary); width:54px; text-align:right; flex-shrink:0; }
.goal-bar-track, .xg-bar-track { flex:1; height:18px; background:var(--surface2); border-radius:4px; overflow:hidden; }
.goal-bar-fill, .xg-bar-fill {
  height:100%; border-radius:4px; display:flex; align-items:center;
  padding-left:6px; font-size:0.64rem; font-weight:700; color:#fff;
  background:linear-gradient(90deg, #8b5cf6, var(--purple));
}
.xg-bar-fill.home { background:linear-gradient(90deg, #3b82f6, var(--blue)); }
.xg-bar-fill.away { background:linear-gradient(90deg, #e11d48, var(--red)); }
.xg-compare { margin-top:10px; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:10px 12px; }
.xg-compare h5 { font-size:0.7rem; color:var(--text-secondary); margin-bottom:8px; font-weight:700; }
.hafu-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(118px, 1fr)); gap:6px; margin-bottom:12px; }
.hafu-cell {
  background:var(--surface); border:1px solid var(--border); border-radius:6px; padding:7px 9px;
  display:flex; flex-direction:column; gap:2px; text-align:left; font-family:inherit;
}
.hafu-cell.pos-ev { border-color:rgba(21,128,61,.45); background:var(--green-dim); }
.hafu-top { display:flex; justify-content:space-between; align-items:center; font-size:0.74rem; font-weight:700; color:var(--text); }
.hafu-sub { display:flex; justify-content:space-between; align-items:center; font-size:0.66rem; color:var(--dim); }
.ttg-pick-btn {
  padding:1px 6px; border-radius:5px; border:1px solid var(--border); background:var(--surface);
  color:var(--blue); font-size:0.66rem; font-weight:700; cursor:pointer; font-family:inherit;
  flex-shrink:0; transition:var(--transition);
}
.ttg-pick-btn:hover { border-color:var(--blue); background:var(--blue-dim); }
.ttg-pick-btn.selected { background:var(--text); color:var(--surface); border-color:var(--text); }

/* ===== TICKETS / PARLAYS / REVIEW / SYSTEM ===== */
.ticket-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(260px, 1fr)); gap:10px; }
.ticket-card { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius); padding:14px 16px; box-shadow:var(--shadow); }
.ticket-card h4 { font-size:0.76rem; margin-bottom:8px; font-weight:700; }
.ticket-card h4.stable { color:var(--green); }
.ticket-card h4.value { color:var(--blue); }
.ticket-card h4.lottery { color:var(--purple); }
.ticket-item { display:flex; justify-content:space-between; align-items:center; gap:8px; font-size:0.74rem; padding:6px 0; border-bottom:1px solid var(--border); }
.ticket-item:last-child { border-bottom:none; }
.ti-match { color:var(--text-secondary); }
.ti-odds { color:var(--text); font-weight:600; white-space:nowrap; }
.tag-warn { background:var(--amber-dim); color:var(--amber); border-radius:4px; padding:0 4px; font-size:0.66rem; margin-left:4px; }
.ticket-empty { font-size:0.74rem; color:var(--dim); padding:6px 0; }
.ticket-summary { margin-top:10px; display:grid; grid-template-columns:repeat(auto-fit, minmax(110px, 1fr)); gap:6px; }
.ts-chip { background:var(--surface2); border:1px solid var(--border); border-radius:6px; padding:7px 9px; text-align:center; }
.ts-label { font-size:0.62rem; color:var(--dim); }
.ts-val { font-size:0.88rem; font-weight:700; margin-top:1px; }
.sp-detail summary { cursor:pointer; color:var(--blue); font-size:0.74rem; padding:3px 0; user-select:none; }
.ts-row { display:flex; justify-content:space-between; gap:10px; padding:4px 6px; font-size:0.74rem; color:var(--text-secondary); border-bottom:1px dashed var(--border); }
.ts-statline { font-size:0.78rem; padding:8px 0; color:var(--text-secondary); border-bottom:1px dashed var(--border); }
.ts-statline b { color:var(--text); }
.ts-note { font-size:0.72rem; color:var(--text-secondary); margin-top:6px; }
.sp-leg { white-space:nowrap; margin-right:6px; }

.results-summary { display:grid; grid-template-columns:repeat(auto-fit, minmax(130px, 1fr)); gap:8px; margin-bottom:12px; }
.stat { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:10px 12px; box-shadow:var(--shadow); }
.stat .label { font-size:0.68rem; color:var(--dim); }
.stat .value { font-size:1.25rem; font-weight:800; margin-top:2px; }
.results-table-wrap { overflow-x:auto; }
.results-table { width:100%; border-collapse:collapse; font-size:0.74rem; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius); overflow:hidden; box-shadow:var(--shadow); }
.results-table tr.hit td { background:var(--green-dim); }
.results-table tr.miss td { background:var(--red-dim); }
.result-icon { display:inline-flex; align-items:center; justify-content:center; width:20px; height:20px; border-radius:50%; font-size:0.7rem; font-weight:800; }
.result-icon.hit { background:var(--green-dim); color:var(--green); }
.result-icon.miss { background:var(--red-dim); color:var(--red); }

.sys-grid { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:10px; }
.sys-card { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius); padding:14px 16px; box-shadow:var(--shadow); }
.sys-card h4 { font-size:0.72rem; color:var(--dim); margin-bottom:8px; font-weight:700; }
.sys-row { display:flex; justify-content:space-between; align-items:center; font-size:0.74rem; padding:4px 0; }
.sys-row .k { color:var(--dim); }
.sys-row .v { font-weight:600; color:var(--text); }
.hash { font-family:'SF Mono','Fira Code',monospace; font-size:0.64rem; color:var(--purple); word-break:break-all; margin-top:8px; padding:7px; background:var(--surface2); border-radius:6px; border:1px solid var(--border); }
.tier-indicator { padding:2px 7px; border-radius:4px; font-size:0.68rem; font-weight:700; }
.tier-indicator.safe { background:var(--green-dim); color:var(--green); }
.tier-indicator.caution { background:var(--amber-dim); color:var(--amber); }
.tier-indicator.danger { background:var(--red-dim); color:var(--red); }

.deep-fold { border:1px solid var(--border); border-radius:var(--radius); background:var(--surface); margin:14px 0; overflow:hidden; box-shadow:var(--shadow); }
.deep-fold > summary { list-style:none; cursor:pointer; user-select:none; display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:12px 16px; }
.deep-fold > summary::-webkit-details-marker { display:none; }
.deep-fold > summary::before { content:'▸'; color:var(--dim); font-size:0.8rem; transition:transform .15s; }
.deep-fold[open] > summary::before { transform:rotate(90deg); }
.deep-fold-title { font-weight:700; font-size:0.84rem; color:var(--text); }
.deep-fold-meta { font-size:0.72rem; color:var(--dim); }
.deep-fold-hint { margin-left:auto; font-size:0.68rem; color:var(--blue); font-weight:600; }
.deep-fold[open] .deep-fold-hint { display:none; }
.deep-fold-body { padding:6px 16px 14px; border-top:1px solid var(--border); }

.tr-cta { display:flex; align-items:center; justify-content:space-between; gap:14px; flex-wrap:wrap; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius); padding:15px 18px; margin:20px 0 6px; box-shadow:var(--shadow); }
.tr-cta-title { font-weight:700; font-size:0.9rem; color:var(--text); }
.tr-cta-sub { font-size:0.74rem; color:var(--text-secondary); margin-top:2px; }
.tr-cta-btn { background:var(--text); color:var(--surface); font-size:0.76rem; font-weight:600; padding:7px 14px; border-radius:8px; white-space:nowrap; transition:var(--transition); }
.tr-cta-btn:hover { background:var(--blue); color:#fff; text-decoration:none; }
.stale-warn { display:inline-flex; align-items:center; gap:6px; background:var(--amber-dim); color:var(--amber); border:1px solid rgba(180,83,9,.25); border-radius:6px; padding:4px 10px; font-size:0.72rem; font-weight:600; }

.footer { margin-top:38px; padding-top:16px; border-top:1px solid var(--border); font-size:0.72rem; color:var(--dim); line-height:1.7; }
.footer .chain { font-family:'SF Mono','Fira Code',monospace; font-size:0.66rem; color:var(--text-secondary); background:var(--surface); padding:8px 12px; border-radius:var(--radius-sm); border:1px solid var(--border); margin-bottom:8px; overflow-x:auto; white-space:nowrap; }
.footer .disclaimer { margin-top:4px; }

/* ===== PARLAY SLIP 2.0 (M串N + DUTCHING + SAVED SLIPS) ===== */
.slip-fab {
  position:fixed; right:20px; bottom:20px; z-index:90;
  display:none; align-items:center; gap:8px; padding:10px 16px;
  border-radius:999px; border:none; background:var(--text); color:var(--surface);
  font-size:0.78rem; font-weight:700; cursor:pointer; box-shadow:var(--shadow-lift);
  font-family:inherit; transition:var(--transition);
}
.slip-fab.visible { display:inline-flex; }
.slip-fab:hover { background:var(--blue); color:#fff; }
.slip-fab-cnt { background:var(--green); color:#fff; border-radius:999px; padding:1px 7px; font-size:0.7rem; font-weight:800; }
.slip-panel {
  position:fixed; right:20px; bottom:74px; z-index:95; width:385px; max-height:80vh;
  display:none; flex-direction:column;
  background:var(--surface); border:1px solid var(--border-light); border-radius:var(--radius);
  box-shadow:var(--shadow-lift); overflow:hidden;
}
.slip-panel.open { display:flex; }
.slip-head { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:10px 14px; background:var(--surface2); border-bottom:1px solid var(--border); }
.slip-tabs { display:inline-flex; gap:4px; }
.slip-tab-btn { padding:3px 9px; border-radius:6px; border:1px solid var(--border); background:var(--surface); color:var(--text-secondary); font-size:0.72rem; font-weight:700; cursor:pointer; font-family:inherit; }
.slip-tab-btn.active { background:var(--text); color:var(--surface); border-color:var(--text); }
.slip-head-actions { display:flex; gap:5px; }
.slip-mini-btn { padding:3px 8px; border-radius:5px; border:1px solid var(--border); background:var(--surface); color:var(--text-secondary); font-size:0.68rem; font-weight:600; cursor:pointer; font-family:inherit; }
.slip-mini-btn:hover { border-color:var(--blue); color:var(--blue); }
.slip-body { padding:10px 14px; overflow-y:auto; flex:1; display:flex; flex-direction:column; gap:8px; }
.slip-match { border:1px solid var(--border); border-radius:var(--radius-sm); padding:8px 10px; background:var(--bg); }
.slip-match-head { display:flex; justify-content:space-between; align-items:center; gap:6px; margin-bottom:5px; }
.slip-match-name { font-size:0.74rem; font-weight:700; color:var(--text); }
.slip-chips { display:flex; flex-wrap:wrap; gap:5px; }
.slip-chip { display:inline-flex; align-items:center; gap:4px; padding:3px 7px; border-radius:5px; background:var(--surface); border:1px solid var(--border); font-size:0.68rem; font-weight:600; color:var(--text); cursor:pointer; font-family:inherit; }
.slip-chip:hover { border-color:var(--red); color:var(--red); }
.slip-warn { font-size:0.68rem; color:var(--amber); background:var(--amber-dim); border-radius:5px; padding:5px 8px; font-weight:600; }
.slip-dutch { font-size:0.68rem; color:var(--text-secondary); background:var(--blue-dim); border:1px solid rgba(37,99,235,.22); border-radius:6px; padding:6px 8px; margin-top:5px; line-height:1.45; }
.slip-pass-bar { display:flex; flex-wrap:wrap; gap:4px; padding:6px 14px; background:var(--surface); border-top:1px solid var(--border); }
.pass-pill { padding:3px 8px; border-radius:6px; border:1px solid var(--border); background:var(--surface2); color:var(--text-secondary); font-size:0.68rem; font-weight:700; cursor:pointer; font-family:inherit; }
.pass-pill.active { background:var(--blue); color:#fff; border-color:var(--blue); }
.slip-foot { padding:10px 14px; border-top:1px solid var(--border); background:var(--surface2); display:flex; flex-direction:column; gap:8px; }
.slip-metrics { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:6px; }
.slip-metric { background:var(--surface); border:1px solid var(--border); border-radius:6px; padding:6px 8px; }
.slip-metric .k { font-size:0.62rem; color:var(--dim); }
.slip-metric .v { font-size:0.78rem; font-weight:800; color:var(--text); font-variant-numeric:tabular-nums; }
.slip-ctrl { display:flex; align-items:center; justify-content:space-between; gap:6px; }
.slip-mult-wrap { display:flex; align-items:center; gap:5px; font-size:0.72rem; font-weight:600; color:var(--text-secondary); }
.slip-mult-input { width:52px; padding:4px 6px; border:1px solid var(--border); border-radius:6px; text-align:center; font-weight:700; font-size:0.76rem; background:var(--surface); color:var(--text); }
.slip-copy-btn, .slip-save-btn { padding:7px 10px; border:none; border-radius:7px; font-size:0.72rem; font-weight:700; cursor:pointer; font-family:inherit; }
.slip-save-btn { background:var(--green); color:#fff; }
.slip-copy-btn { flex:1; background:var(--blue); color:#fff; }
.slip-copy-btn:hover, .slip-save-btn:hover { opacity:0.92; }
.saved-card { border:1px solid var(--border); border-radius:var(--radius-sm); padding:8px 10px; background:var(--bg); font-size:0.7rem; }
.saved-top { display:flex; justify-content:space-between; align-items:center; gap:6px; font-weight:700; margin-bottom:4px; }
.saved-status { padding:1px 6px; border-radius:4px; font-size:0.64rem; }
.saved-status.won { background:var(--green-dim); color:var(--green); }
.saved-status.lost { background:var(--red-dim); color:var(--red); }
.saved-status.pending { background:var(--surface2); color:var(--dim); }

/* ===== BRIEF SHARE MODAL ===== */
.brief-modal {
  position:fixed; inset:0; z-index:120; background:rgba(15,23,42,.55);
  display:none; align-items:center; justify-content:center; padding:16px;
}
.brief-modal.open { display:flex; }
.brief-card {
  width:100%; max-width:520px; max-height:86vh; overflow-y:auto;
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  padding:16px 18px; box-shadow:var(--shadow-lift);
}
.brief-card-head { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; }
.brief-pre {
  background:var(--surface2); border:1px solid var(--border); border-radius:var(--radius-sm);
  padding:10px 12px; font-size:0.74rem; white-space:pre-wrap; line-height:1.55; color:var(--text);
}

/* ===== 首屏预测质量区 / 同档历史标签 / 新数据提示（2026-12 重构） ===== */
.hero-wrap { margin:12px 0; border:1px solid var(--border); border-radius:var(--radius); background:var(--surface); box-shadow:var(--shadow); overflow:hidden; }
.hero-grid { display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); }
.hero-cell { padding:12px 14px; border-right:1px solid var(--border); min-width:0; }
.hero-cell:last-child { border-right:0; }
.hero-foot { display:flex; flex-wrap:wrap; gap:6px 14px; align-items:center; padding:8px 14px; border-top:1px solid var(--border); font-size:0.72rem; color:var(--dim); background:var(--surface2); }
.hero-note { opacity:.8; }
.money-fold { margin:8px 0 12px; }
.money-fold > summary { font-size:0.78rem; color:var(--dim); }
.conf-chip { display:inline-block; font-size:0.68rem; font-weight:700; padding:1px 7px; border-radius:10px; border:1px solid var(--border); background:var(--surface2); color:var(--dim); }
.conf-chip.conf-hi { color:var(--green); border-color:var(--green); }
.conf-chip.conf-mid { color:var(--amber); }
.fresh-toast { position:fixed; left:50%; transform:translateX(-50%); bottom:18px; z-index:60; background:var(--text); color:var(--surface); padding:8px 14px; border-radius:20px; font-size:0.8rem; box-shadow:var(--shadow); cursor:pointer; }
.fresh-toast[hidden] { display:none; }
@media (max-width:780px) { .hero-grid { grid-template-columns:repeat(2, minmax(0,1fr)); } .hero-cell:nth-child(2n) { border-right:0; } .hero-cell:nth-child(-n+2) { border-bottom:1px solid var(--border); } }

/* ===== RESPONSIVE MEDIA QUERIES (MUST STAY AT BOTTOM TO WIN CASCADE) ===== */
@media (max-width:900px) {
  .summary-strip { grid-template-columns:repeat(3, minmax(0, 1fr)); }
  .sum-cell { border-bottom:1px solid var(--border); }
  .sys-grid { grid-template-columns:1fr; }
}
@media (max-width:780px) {
  .match-board-head { display:none; }
  .match-header {
    grid-template-columns:1fr auto; grid-template-areas:"meta chev" "teams teams" "pick pick" "probs probs";
    gap:8px 10px; padding:12px 14px;
  }
  .m-meta { grid-area:meta; flex-direction:row; align-items:center; flex-wrap:wrap; gap:6px; }
  .m-chevron { grid-area:chev; }
  .m-teams { grid-area:teams; }
  .m-pick { grid-area:pick; align-items:flex-start; text-align:left; }
  .m-pick-top, .m-pick-sub { justify-content:flex-start; }
  .m-team-name { font-size:0.95rem; }
  .m-probs { grid-area:probs; }
  .odd-cell { min-height:40px; padding:6px 3px; }
  .focus-strip { grid-template-columns:1fr; }
  .board-toolbar { flex-direction:column; align-items:stretch; }
  .search-input { width:100%; }
  .wf-row { grid-template-columns:112px 1fr 40px 48px; }
}
@media (max-width:560px) {
  .page { padding:0 10px 80px; }
  .topbar { padding:10px 10px; margin-left:-10px; margin-right:-10px; gap:8px; }
  .summary-strip { grid-template-columns:repeat(2, minmax(0, 1fr)); }
  .page-tab-btn { padding:5px 11px; font-size:0.75rem; }
  .ev-grid { grid-template-columns:1fr; }
  .slip-panel { left:10px; right:10px; width:auto; bottom:72px; }
  .slip-fab { right:12px; bottom:14px; }
}
""".strip()

TRACK_RECORD_STYLES_CSS = """
* { margin:0; padding:0; box-sizing:border-box; }
body {
  background:var(--bg); color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"Inter","Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  line-height:1.55; -webkit-font-smoothing:antialiased;
}
.tabular, table, .kpi .value { font-variant-numeric:tabular-nums; }
a { color:var(--blue); text-decoration:none; }
a:hover { text-decoration:underline; }
.page { max-width:1060px; margin:0 auto; padding:0 16px 56px; }
.topbar {
  position:sticky; top:0; z-index:50;
  display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap;
  padding:12px 16px; margin-left:-16px; margin-right:-16px; margin-bottom:18px;
  background:var(--surface); box-shadow:0 1px 3px rgba(15,23,42,.06);
  border-bottom:1px solid var(--border);
}
.brand { display:flex; align-items:baseline; gap:10px; }
.brand h1 { font-size:1.05rem; font-weight:800; letter-spacing:-0.02em; }
.brand .sub { color:var(--dim); font-size:0.74rem; font-variant-numeric:tabular-nums; }
.topbar-right { display:flex; align-items:center; gap:8px; }
.seg-tabs { display:inline-flex; gap:2px; padding:3px; background:var(--surface2); border:1px solid var(--border); border-radius:10px; }
.page-tab-btn { padding:6px 14px; border:none; border-radius:7px; background:transparent; color:var(--text-secondary); font-size:0.8rem; font-weight:600; cursor:pointer; transition:var(--transition); font-family:inherit; }
.page-tab-btn:hover { color:var(--text); }
.page-tab-btn.active { background:var(--surface); color:var(--text); font-weight:700; box-shadow:var(--shadow); }
.page-tab-panel { display:none; }
.page-tab-panel.active { display:block; }
.nav-link, .icon-btn {
  color:var(--text-secondary); font-size:0.76rem; font-weight:600;
  padding:6px 12px; border:1px solid var(--border); border-radius:8px; background:var(--surface);
  transition:var(--transition); white-space:nowrap; cursor:pointer; font-family:inherit;
}
.nav-link:hover, .icon-btn:hover { color:var(--blue); border-color:var(--blue); text-decoration:none; }
.summary-strip {
  display:grid; grid-template-columns:repeat(5, minmax(0, 1fr));
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  overflow:hidden; margin-bottom:20px; box-shadow:var(--shadow);
}
.sum-cell { padding:14px 16px; border-right:1px solid var(--border); min-width:0; }
.sum-cell:last-child { border-right:none; }
.sum-label { color:var(--dim); font-size:0.68rem; font-weight:600; letter-spacing:0.03em; }
.sum-val { font-size:1.3rem; font-weight:800; margin-top:4px; letter-spacing:-0.02em; font-variant-numeric:tabular-nums; }
.sum-sub { font-size:0.68rem; color:var(--text-secondary); margin-top:3px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.green { color:var(--green); } .amber { color:var(--amber); } .red { color:var(--red); } .blue { color:var(--blue); }
.section-title { font-size:0.88rem; font-weight:700; margin:22px 0 10px; color:var(--text); display:flex; align-items:baseline; justify-content:space-between; gap:8px; flex-wrap:wrap; }
.section-title .st-note { font-size:0.72rem; color:var(--dim); font-weight:500; }
.card { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius); padding:14px 16px; margin-bottom:12px; box-shadow:var(--shadow); }
.two-col { display:grid; grid-template-columns:repeat(auto-fit, minmax(320px, 1fr)); gap:12px; align-items:start; }
.chart-card { padding:12px 14px; }
.chart-head { display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; font-size:0.76rem; font-weight:700; color:var(--text); margin-bottom:8px; }
.chart-sub { font-size:0.68rem; color:var(--text-secondary); font-weight:600; }
.tr-svg { display:block; width:100%; height:auto; }
.exp-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(250px, 1fr)); gap:10px; margin-top:6px; }
.exp-card { background:var(--bg); border:1px solid var(--border); border-radius:var(--radius-sm); padding:10px 12px; display:flex; flex-direction:column; gap:4px; }
.exp-top { display:flex; justify-content:space-between; align-items:center; gap:6px; }
.exp-id { font-weight:800; font-size:0.8rem; color:var(--text); }
.exp-badge { font-size:0.64rem; font-weight:700; padding:1px 7px; border-radius:999px; }
.exp-pass { background:var(--green-dim); color:var(--green); }
.exp-active { background:var(--blue-dim); color:var(--blue); }
.exp-blocked { background:var(--amber-dim); color:var(--amber); }
.exp-fail { background:var(--surface2); color:var(--dim); }
.exp-hyp { font-size:0.74rem; font-weight:600; color:var(--text); line-height:1.4; }
.exp-meta { font-size:0.66rem; color:var(--dim); }
.exp-res { font-size:0.68rem; color:var(--text-secondary); line-height:1.45; }
.stat { background:var(--surface2); border:1px solid var(--border); border-radius:var(--radius-sm); padding:10px 14px; min-width:115px; }
.stat .label { font-size:0.68rem; color:var(--dim); }
.stat .value { font-size:1.2rem; font-weight:800; margin-top:2px; }
table { width:100%; border-collapse:collapse; font-size:0.78rem; }
th { text-align:left; color:var(--dim); font-weight:600; padding:8px 10px; border-bottom:1px solid var(--border); background:var(--surface2); font-size:0.72rem; }
th:first-child { border-radius:6px 0 0 6px; }
th:last-child { border-radius:0 6px 6px 0; }
td { padding:8px 10px; border-bottom:1px solid var(--border); color:var(--text-secondary); }
tr:last-child td { border-bottom:none; }
.edge-table, .data-table { width:100%; border-collapse:collapse; font-size:0.78rem; }
.ev-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:20px; }
.ev-grid > div { min-width:0; }
.ev-table-wrap { overflow-x:auto; }
.note { color:var(--text-secondary); font-size:0.72rem; margin-top:8px; }
.evo-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(210px, 1fr)); gap:10px; }
.evo-card { background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); padding:13px 14px; box-shadow:var(--shadow); min-width:0; }
.evo-title { font-size:0.7rem; color:var(--dim); margin-bottom:4px; font-weight:600; }
.evo-verdict { font-size:1rem; font-weight:800; }
.evo-detail { font-size:0.7rem; color:var(--text-secondary); margin-top:5px; line-height:1.5; overflow-wrap:anywhere; word-break:break-word; }
.evo-chip { display:inline-block; background:var(--surface2); border-radius:4px; padding:1px 6px; margin:2px 4px 2px 0; font-size:0.66rem; }
.evo-chip i { color:var(--dim); font-style:normal; font-size:0.62rem; }
.deep-fold { border:1px solid var(--border); border-radius:var(--radius); background:var(--surface); margin:12px 0; overflow:hidden; box-shadow:var(--shadow); }
.deep-fold > summary { list-style:none; cursor:pointer; user-select:none; display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:12px 16px; }
.deep-fold > summary::-webkit-details-marker { display:none; }
.deep-fold > summary::before { content:'▸'; color:var(--dim); font-size:0.8rem; transition:transform .15s; }
.deep-fold[open] > summary::before { transform:rotate(90deg); }
.deep-fold-title { font-weight:700; font-size:0.86rem; color:var(--text); }
.deep-fold-meta { font-size:0.72rem; color:var(--dim); }
.deep-fold-hint { margin-left:auto; font-size:0.68rem; color:var(--blue); font-weight:600; }
.deep-fold[open] .deep-fold-hint { display:none; }
.deep-fold-body { padding:6px 16px 14px; border-top:1px solid var(--border); }
.lm-wrap { overflow-x:auto; }
.lm-table th, .lm-table td { padding:6px 8px; text-align:center; font-size:0.74rem; }
.lm-table th:nth-child(2), .lm-table td:nth-child(2) { text-align:left; font-weight:600; color:var(--text); }
.lm-cat { display:inline-block; padding:1px 7px; border-radius:10px; font-size:0.62rem; font-weight:700; }
.lm-cat-tier1 { background:var(--green-dim); color:var(--green); }
.lm-cat-tier2 { background:var(--amber-dim); color:var(--amber); }
.lm-cat-world { background:var(--blue-dim); color:var(--blue); }
.lm-cat-other { background:var(--surface2); color:var(--dim); }
.lm-cat-cup { background:var(--purple-dim); color:var(--purple); }
.stale-warn { display:inline-flex; align-items:center; gap:6px; background:var(--amber-dim); color:var(--amber); border:1px solid rgba(180,83,9,.25); border-radius:6px; padding:4px 10px; font-size:0.72rem; font-weight:600; margin:6px 0; }
.footer { margin-top:36px; padding-top:16px; border-top:1px solid var(--border); color:var(--dim); font-size:0.72rem; }
.tr-filter-row { display:flex; align-items:center; gap:8px; margin-bottom:8px; flex-wrap:wrap; }
.tr-search { padding:5px 10px; border-radius:7px; border:1px solid var(--border); background:var(--surface); color:var(--text); font-size:0.74rem; font-family:inherit; min-width:170px; }
@media (max-width:860px) {
  .summary-strip { grid-template-columns:repeat(3, minmax(0, 1fr)); }
  .sum-cell { border-bottom:1px solid var(--border); }
}
@media (max-width:560px) {
  .summary-strip { grid-template-columns:repeat(2, minmax(0, 1fr)); }
  .topbar { gap:8px; }
  .page-tab-btn { padding:5px 10px; font-size:0.75rem; }
  .ev-grid { grid-template-columns:1fr; }
}
""".strip()

WORKBENCH_JS = r"""
(function() {
  // ===== THEME TOGGLE (LIGHT / DARK) =====
  var themeBtn = document.getElementById('theme-toggle');
  function applyTheme(t) {
    document.documentElement.setAttribute('data-theme', t);
    if (themeBtn) themeBtn.textContent = (t === 'dark') ? '☀ 亮色' : '☾ 暗黑';
  }
  var savedTheme = '';
  try { savedTheme = localStorage.getItem('fe_theme') || ''; } catch (e) {}
  if (!savedTheme && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
    savedTheme = 'dark';
  }
  applyTheme(savedTheme || 'light');
  if (themeBtn) {
    themeBtn.addEventListener('click', function() {
      var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('fe_theme', next); } catch (e) {}
    });
  }

  // ===== DATE JUMP =====
  var dateLabel = document.getElementById('date-jump-label');
  var dateInput = document.getElementById('date-jump');
  if (dateLabel && dateInput) {
    dateLabel.addEventListener('click', function() {
      try { if (dateInput.showPicker) dateInput.showPicker(); else { dateInput.focus(); dateInput.click(); } }
      catch (err) { try { dateInput.focus(); } catch (e2) {} }
    });
    dateInput.addEventListener('change', function() {
      var v = this.value;
      var dates = window.ALL_DATES || [];
      if (!v || !dates.length) return;
      var best = dates[0], bestGap = Infinity;
      for (var i = 0; i < dates.length; i++) {
        var g = Math.abs(new Date(dates[i]) - new Date(v));
        if (g < bestGap) { bestGap = g; best = dates[i]; }
      }
      if (best) location.href = best + '.html';
    });
  }
  document.addEventListener('click', function(e) {
    var d = document.querySelector('.date-all');
    if (d && !d.contains(e.target)) d.removeAttribute('open');
  });

  // ===== PAGE TABS =====
  document.querySelectorAll('.page-tab-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var panelId = this.getAttribute('data-panel');
      document.querySelectorAll('.page-tab-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      document.querySelectorAll('.page-tab-panel').forEach(function(p) { p.classList.remove('active'); });
      var panel = document.getElementById(panelId);
      if (panel) panel.classList.add('active');
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  });

  // ===== CLICKABLE FOCUS RADAR -> SCROLL & EXPAND =====
  document.querySelectorAll('.focus-col[data-target-mid]').forEach(function(card) {
    card.addEventListener('click', function() {
      var mid = this.getAttribute('data-target-mid');
      if (!mid) return;
      var sec = document.querySelector('.league-section[data-mid="' + CSS.escape(mid) + '"]');
      if (!sec) return;
      sec.classList.remove('hidden');
      var matchEl = sec.querySelector('.match');
      if (matchEl) {
        ensureDetail(matchEl);
        matchEl.classList.add('expanded');
        matchEl.classList.remove('flash-highlight');
        void matchEl.offsetWidth;
        matchEl.classList.add('flash-highlight');
      }
      sec.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  });

  // ===== MATCH CARD EXPAND & INNER TABS =====
  // 2026-12 重构：展开抽屉内容放在 <template> 里，首次展开才插入 DOM。
  // 重日页(30场)的 DOM 节点由约 1.6 万降到约 3 千，低端手机首屏渲染明显更快；标签切换改为事件委托。
  function ensureDetail(matchEl) {
    var d = matchEl && matchEl.querySelector('.match-detail');
    if (!d || d.getAttribute('data-ready') === '1') return;
    var t = d.querySelector('template.detail-tpl');
    if (t) { d.appendChild(t.content.cloneNode(true)); t.remove(); }
    d.setAttribute('data-ready', '1');
  }
  document.querySelectorAll('.match-header').forEach(function(header) {
    header.addEventListener('click', function() {
      var m = this.closest('.match');
      ensureDetail(m);
      m.classList.toggle('expanded');
    });
  });
  document.addEventListener('click', function(e) {
    var btn = e.target.closest && e.target.closest('.tab-btn');
    if (!btn) return;
    e.stopPropagation();
    var panel = btn.closest('.match-detail');
    if (!panel) return;
    var tabId = btn.getAttribute('data-tab');
    panel.querySelectorAll('.tab-btn').forEach(function(b) { b.classList.remove('active'); });
    panel.querySelectorAll('.tab-content').forEach(function(c) { c.classList.remove('active'); });
    btn.classList.add('active');
    var target = panel.querySelector('#' + tabId);
    if (target) target.classList.add('active');
  });

  // ===== STARRED MATCHES (localStorage) =====
  var starredSet = {};
  try {
    var rawStars = JSON.parse(localStorage.getItem('fe_starred_matches') || '[]');
    if (Array.isArray(rawStars)) rawStars.forEach(function(id) { starredSet[id] = true; });
  } catch (e) {}
  function syncStars() {
    var starCnt = 0;
    document.querySelectorAll('.star-btn').forEach(function(b) {
      var mid = b.getAttribute('data-star-mid') || '';
      var on = !!starredSet[mid];
      b.classList.toggle('starred', on);
      b.textContent = on ? '★' : '☆';
      var sec = b.closest('.league-section');
      if (sec) sec.setAttribute('data-starred', on ? '1' : '0');
      if (on) starCnt++;
    });
    var cntEl = document.getElementById('qf-star-cnt');
    if (cntEl) cntEl.textContent = String(starCnt);
  }
  document.querySelectorAll('.star-btn').forEach(function(b) {
    b.addEventListener('click', function(e) {
      e.stopPropagation();
      var mid = this.getAttribute('data-star-mid') || '';
      if (!mid) return;
      if (starredSet[mid]) delete starredSet[mid];
      else starredSet[mid] = true;
      try { localStorage.setItem('fe_starred_matches', JSON.stringify(Object.keys(starredSet))); } catch (err) {}
      syncStars();
      applyBoardFilters();
    });
  });

  // ===== JOINT LEAGUE + QUICK FILTER + SEARCH + SORT =====
  var activeLeague = 'all';
  var activeQf = 'all';
  var searchQuery = '';
  var searchInp = document.getElementById('match-search');

  function applyBoardFilters() {
    var q = (searchQuery || '').trim().toLowerCase();
    document.querySelectorAll('.league-section').forEach(function(sec) {
      var lgOk = (activeLeague === 'all')
        || (sec.getAttribute('data-league') === activeLeague)
        || (activeLeague === 'value' && sec.getAttribute('data-value') === '1');
      var qfOk = true;
      if (activeQf === 'single') qfOk = sec.getAttribute('data-single') === '1';
      else if (activeQf === 'ev') qfOk = sec.getAttribute('data-has-ev') === '1';
      else if (activeQf === 'steady') {
        var mp = parseFloat(sec.getAttribute('data-max-prob') || '0');
        qfOk = mp >= 0.58 && sec.getAttribute('data-risk') === '0';
      } else if (activeQf === 'conf') qfOk = parseFloat(sec.getAttribute('data-max-prob') || '0') >= 0.60;
      else if (activeQf === 'draw') qfOk = sec.getAttribute('data-drawzone') === '1';
      else if (activeQf === 'risk') qfOk = sec.getAttribute('data-risk') === '1';
      else if (activeQf === 'settled') qfOk = sec.getAttribute('data-settled') === '1';
      else if (activeQf === 'unsettled') qfOk = sec.getAttribute('data-settled') !== '1';
      else if (activeQf === 'starred') qfOk = sec.getAttribute('data-starred') === '1';

      var qOk = true;
      if (q) {
        var hay = (sec.getAttribute('data-search') || '').toLowerCase();
        qOk = hay.indexOf(q) !== -1;
      }
      sec.classList.toggle('hidden', !(lgOk && qfOk && qOk));
    });
  }
  syncStars();
  if (searchInp) {
    searchInp.addEventListener('input', function() {
      searchQuery = this.value || '';
      applyBoardFilters();
    });
  }
  document.querySelectorAll('.league-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      activeLeague = this.getAttribute('data-league') || 'all';
      document.querySelectorAll('.league-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      applyBoardFilters();
    });
  });
  document.querySelectorAll('.qf-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      activeQf = this.getAttribute('data-qf') || 'all';
      document.querySelectorAll('.qf-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      applyBoardFilters();
    });
  });
  document.querySelectorAll('.sort-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var mode = this.getAttribute('data-sort') || 'time';
      document.querySelectorAll('.sort-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      var board = document.getElementById('match-board');
      if (!board) return;
      var items = Array.prototype.slice.call(board.querySelectorAll('.league-section'));
      items.sort(function(a, b) {
        if (mode === 'num') {
          return parseInt(a.getAttribute('data-num-order') || '0', 10) - parseInt(b.getAttribute('data-num-order') || '0', 10);
        }
        if (mode === 'ev') {
          var diff = parseFloat(b.getAttribute('data-best-ev') || '0') - parseFloat(a.getAttribute('data-best-ev') || '0');
          if (Math.abs(diff) > 1e-6) return diff;
        }
        if (mode === 'conf') {
          var cd = parseFloat(b.getAttribute('data-max-prob') || '0') - parseFloat(a.getAttribute('data-max-prob') || '0');
          if (Math.abs(cd) > 1e-6) return cd;
        }
        return parseInt(a.getAttribute('data-time-order') || '0', 10) - parseInt(b.getAttribute('data-time-order') || '0', 10);
      });
      items.forEach(function(el) { board.appendChild(el); });
    });
  });

  // ===== 新数据提示：轮询 report-status.json，generated_at 变化时提示刷新（file:// 下不启用） =====
  (function() {
    if (!window.fetch || location.protocol === 'file:') return;
    var base = null, toast = null;
    function poll() {
      fetch('report-status.json?ts=' + Date.now(), { cache: 'no-store' })
        .then(function(r) { return r.json(); })
        .then(function(j) {
          var g = j && j.generated_at;
          if (!g) return;
          if (base === null) { base = g; return; }
          if (g !== base && !toast) {
            toast = document.createElement('div');
            toast.className = 'fresh-toast';
            toast.textContent = '有新数据 · 点击刷新';
            toast.addEventListener('click', function() { location.reload(); });
            document.body.appendChild(toast);
          }
        }).catch(function() {});
    }
    poll();
    setInterval(poll, 300000);
  })();

  // ===== PARLAY CALCULATOR 2.0 (M串N + DUTCHING + SAVED SLIPS) =====
  var slipSelections = {};
  var slipLastSummary = '';
  var activeSlipTab = 'current';
  var selectedPassKey = 'full';

  function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function calProb(rawProb, isTop) {
    var p = parseFloat(rawProb) || 0;
    var PC = window.PARLAY_CAL;
    if (!p || !PC || !PC.table || !isTop) return p;
    var tbl = PC.table, keys = Object.keys(tbl);
    for (var i = 0; i < keys.length; i++) {
      var lo = parseFloat(keys[i]);
      var hi = lo >= 0.70 ? 1.01 : lo + 0.05;
      if (p >= lo - 1e-6 && p < hi) return Math.max(0.03, Math.min(0.96, parseFloat(tbl[keys[i]]) || p));
    }
    if (PC.overall) return Math.min(p, Math.max(p * 0.92, parseFloat(PC.overall)));
    return p;
  }

  function passModesForCount(m) {
    if (m <= 1) return [{ key: '1x1', label: '单关', sizes: [1] }];
    if (m === 2) return [{ key: '2x1', label: '2串1', sizes: [2] }];
    if (m === 3) return [
      { key: '3x1', label: '3串1', sizes: [3] },
      { key: '3x3', label: '3串3(错1可中)', sizes: [2] },
      { key: '3x4', label: '3串4(2+3串)', sizes: [2, 3] }
    ];
    if (m === 4) return [
      { key: '4x1', label: '4串1', sizes: [4] },
      { key: '4x4', label: '4串4(错1)', sizes: [3] },
      { key: '4x6', label: '4串6(双串)', sizes: [2] },
      { key: '4x11', label: '4串11(全容错)', sizes: [2, 3, 4] }
    ];
    return [
      { key: m + 'x1', label: m + '串1', sizes: [m] },
      { key: m + 'x' + m, label: m + '串' + m + '(错1)', sizes: [m - 1] }
    ];
  }

  function subsetsOfSize(arr, k) {
    var res = [];
    function bt(start, cur) {
      if (cur.length === k) { res.push(cur.slice()); return; }
      for (var i = start; i <= arr.length - (k - cur.length); i++) {
        cur.push(arr[i]); bt(i + 1, cur); cur.pop();
      }
    }
    bt(0, []);
    return res;
  }

  function syncOddCellClasses() {
    document.querySelectorAll('.odd-cell').forEach(function(btn) {
      var k = btn.getAttribute('data-mid') + '|' + btn.getAttribute('data-mkt') + '|' + btn.getAttribute('data-sel');
      btn.classList.toggle('selected', !!slipSelections[k]);
    });
  }

  function loadSavedSlips() {
    try {
      var arr = JSON.parse(localStorage.getItem('fe_saved_slips') || '[]');
      return Array.isArray(arr) ? arr : [];
    } catch (e) { return []; }
  }
  function saveSlipsList(arr) {
    try { localStorage.setItem('fe_saved_slips', JSON.stringify(arr.slice(0, 30))); } catch (e) {}
  }

  function evalSelectionResult(sel, res) {
    if (!res || res.home_score === null || res.home_score === undefined) return null;
    var hs = parseInt(res.home_score, 10), as = parseInt(res.away_score, 10);
    if (sel.mkt === 'had') {
      var act = hs > as ? 'h' : (hs === as ? 'd' : 'a');
      return sel.sel === act;
    }
    if (sel.mkt === 'hhad') {
      var hcap = 0;
      if (sel.hcap !== undefined && sel.hcap !== null && String(sel.hcap) !== '') {
        var parsed = parseFloat(sel.hcap);
        hcap = isNaN(parsed) ? 0 : parsed;
      } else {
        var lbl = String(sel.mktLabel || '');
        var mc = lbl.match(/主(让|受)(\d+(?:\.\d+)?)/);
        if (mc) {
          hcap = (mc[1] === '让' ? -1 : 1) * parseFloat(mc[2]);
        } else if (lbl.indexOf('平手') >= 0) {
          hcap = 0;
        } else {
          var m = lbl.match(/([+-]?\d+(?:\.\d+)?)/);
          hcap = m ? parseFloat(m[1]) : 0;
        }
      }
      var diff = (hs - as) + hcap;
      var hact = diff > 0 ? 'hh' : (diff === 0 ? 'hd' : 'ha');
      return sel.sel === hact;
    }
    if (sel.mkt === 'crs') return sel.sel === (hs + ':' + as);
    if (sel.mkt === 'ttg') {
      var tot = Math.min(7, hs + as);
      return String(sel.sel) === String(tot);
    }
    return null;
  }

  function renderSavedSlipsView() {
    var body = document.getElementById('slip-body');
    var passBar = document.getElementById('slip-pass-bar');
    var foot = document.getElementById('slip-foot');
    if (passBar) passBar.innerHTML = '';
    if (foot) foot.style.display = 'none';
    if (!body) return;
    var slips = loadSavedSlips();
    var resultsMap = window.PAGE_RESULTS || {};
    if (!slips.length) {
      body.innerHTML = '<div class="slip-warn">暂无已保存模拟票。在当前选单点击「存票夹」，次日结算后自动批改盈亏。</div>';
      return;
    }
    var html = '';
    slips.forEach(function(sp, idx) {
      var allSettled = true, anyHit = true;
      var legNotes = [];
      (sp.legs || []).forEach(function(leg) {
        var r = resultsMap[leg.mid];
        var ok = evalSelectionResult(leg, r);
        if (ok === null) allSettled = false;
        else if (!ok) anyHit = false;
        var mark = ok === true ? '✓' : (ok === false ? '✗' : '…');
        legNotes.push(escHtml((leg.jc || leg.match) + ' ' + leg.selLabel + '@' + leg.odd.toFixed(2) + ' ' + mark));
      });
      var stCls = !allSettled ? 'pending' : (anyHit ? 'won' : 'lost');
      var stTxt = !allSettled ? '待结算' : (anyHit ? ('命中 · 约¥' + (sp.minRet || 0).toFixed(0)) : '未中');
      html += '<div class="saved-card">'
        + '<div class="saved-top"><span>' + escHtml(sp.date + ' · ' + sp.passLabel + ' · ¥' + sp.cost) + '</span>'
        + '<span class="saved-status ' + stCls + '">' + stTxt + '</span></div>'
        + '<div style="color:var(--text-secondary);line-height:1.45">' + legNotes.join('<br>') + '</div>'
        + '<div style="margin-top:4px;text-align:right"><button type="button" class="slip-mini-btn" data-del-saved="' + idx + '">删除</button></div>'
        + '</div>';
    });
    body.innerHTML = html;
    body.querySelectorAll('[data-del-saved]').forEach(function(b) {
      b.addEventListener('click', function() {
        var i = parseInt(this.getAttribute('data-del-saved'), 10);
        var arr = loadSavedSlips();
        arr.splice(i, 1);
        saveSlipsList(arr);
        renderSavedSlipsView();
      });
    });
  }

  function renderSlip() {
    syncOddCellClasses();
    var fab = document.getElementById('slip-fab');
    var panel = document.getElementById('slip-panel');
    var fabCnt = document.getElementById('slip-fab-cnt');
    var body = document.getElementById('slip-body');
    var metrics = document.getElementById('slip-metrics');
    var passBar = document.getElementById('slip-pass-bar');
    var foot = document.getElementById('slip-foot');
    var multInp = document.getElementById('slip-mult');
    if (!fab || !panel || !body || !metrics) return;

    var grouped = {}, matchOrder = [];
    Object.keys(slipSelections).forEach(function(k) {
      var s = slipSelections[k];
      if (!grouped[s.mid]) { grouped[s.mid] = []; matchOrder.push(s.mid); }
      grouped[s.mid].push(s);
    });
    var mCount = matchOrder.length;
    var savedCount = loadSavedSlips().length;
    fabCnt.textContent = mCount + '场';
    fab.classList.toggle('visible', mCount > 0 || savedCount > 0);

    if (activeSlipTab === 'saved') {
      renderSavedSlipsView();
      return;
    }
    if (foot) foot.style.display = 'flex';
    if (mCount === 0) {
      if (passBar) passBar.innerHTML = '';
      body.innerHTML = '<div class="slip-warn">点击赛程中的胜平负、让球、波胆或总进球赔率格开始模拟组票。</div>';
      metrics.innerHTML = '';
      slipLastSummary = '';
      return;
    }

    var modes = passModesForCount(mCount);
    var curMode = modes.find(function(x) { return x.key === selectedPassKey; }) || modes[0];
    selectedPassKey = curMode.key;

    if (passBar) {
      passBar.innerHTML = modes.map(function(md) {
        return '<button type="button" class="pass-pill' + (md.key === curMode.key ? ' active' : '') + '" data-pass="' + md.key + '">' + escHtml(md.label) + '</button>';
      }).join('');
      passBar.querySelectorAll('.pass-pill').forEach(function(btn) {
        btn.addEventListener('click', function() {
          selectedPassKey = this.getAttribute('data-pass');
          renderSlip();
        });
      });
    }

    var mult = Math.max(1, parseInt((multInp && multInp.value) || '1', 10) || 1);
    var hasNonSingle = false, hasMixedMarket = false;
    var bodyHtml = '', summaryParts = [];
    var matchMeta = [];

    matchOrder.forEach(function(mid) {
      var items = grouped[mid], mkts = {}, mMin = Infinity, mMax = 0, mExp = 0, mHit = 0;
      var chipsHtml = '', txtParts = [];
      items.forEach(function(s) {
        mkts[s.mkt] = true;
        if (s.single !== '1') hasNonSingle = true;
        if (s.odd < mMin) mMin = s.odd;
        if (s.odd > mMax) mMax = s.odd;
        var cp = calProb(s.prob, s.isTop === '1');
        mExp += cp * s.odd;
        mHit += cp;
        var prefix = (s.mkt !== 'had') ? (s.mktLabel + '·') : '';
        chipsHtml += '<button type="button" class="slip-chip" data-slip-key="' + escHtml(s.key) + '">'
          + escHtml(prefix + s.selLabel + ' ' + s.odd.toFixed(2)) + ' ×</button>';
        txtParts.push(prefix + s.selLabel + s.odd.toFixed(2));
      });
      if (Object.keys(mkts).length > 1) hasMixedMarket = true;

      // Dutching 等额回报配平器（同场同玩法双选/三选防平时）
      var dutchHtml = '';
      if (items.length >= 2 && Object.keys(mkts).length === 1) {
        var invSum = items.reduce(function(acc, x) { return acc + 1 / x.odd; }, 0);
        var synthOdd = 1 / invSum;
        var budget = 100;
        var allocs = items.map(function(x) {
          var st = Math.max(2, Math.round((budget * (1 / x.odd) / invSum) / 2) * 2);
          return x.selLabel + ' ¥' + st;
        });
        dutchHtml = '<div class="slip-dutch">⚖ <b>双选配平 (Dutching)</b> · 等效赔率 <b>' + synthOdd.toFixed(2)
          + '</b> · 覆盖胜率 ' + (Math.min(0.98, mHit) * 100).toFixed(0) + '%<br>按¥100等额回报分配：' + allocs.join(' + ') + '</div>';
      }

      matchMeta.push({ mid: mid, count: items.length, minOdd: mMin, maxOdd: mMax, exp: mExp, hit: Math.min(0.95, mHit) });
      var headText = (items[0].jc ? (items[0].jc + ' · ') : '') + items[0].match;
      bodyHtml += '<div class="slip-match"><div class="slip-match-head"><span class="slip-match-name">' + escHtml(headText)
        + '</span></div><div class="slip-chips">' + chipsHtml + '</div>' + dutchHtml + '</div>';
      summaryParts.push((items[0].jc || items[0].match) + '[' + txtParts.join('/') + ']');
    });

    if (mCount === 1 && hasNonSingle) bodyHtml += '<div class="slip-warn">⚠ 所选含非单关玩法，体彩至少需 2 场串关</div>';
    if (hasMixedMarket) bodyHtml += '<div class="slip-warn">⚠ 同场混选不同玩法不可合串，出票需拆单</div>';
    if (mCount > 8) bodyHtml += '<div class="slip-warn">⚠ 已超体彩过关 8 场上限</div>';
    body.innerHTML = bodyHtml;
    body.querySelectorAll('.slip-chip').forEach(function(chip) {
      chip.addEventListener('click', function() {
        delete slipSelections[this.getAttribute('data-slip-key')];
        renderSlip();
      });
    });

    // 按当前 M串N 过关方式枚举全部子串
    var totalCombos = 0, minSubRet = Infinity, maxTotalRet = 0, expRetTotal = 0;
    curMode.sizes.forEach(function(k) {
      var subs = subsetsOfSize(matchMeta, k);
      subs.forEach(function(sub) {
        var c = 1, loO = 1, hiO = 1, ex = 1;
        sub.forEach(function(mm) { c *= mm.count; loO *= mm.minOdd; hiO *= mm.maxOdd; ex *= mm.exp; });
        totalCombos += c;
        if (loO < minSubRet) minSubRet = loO;
        maxTotalRet += hiO;
        expRetTotal += ex;
      });
    });

    var cost = 2 * totalCombos * mult;
    var minRet = 2 * mult * (isFinite(minSubRet) ? minSubRet : 0);
    var maxRet = 2 * mult * maxTotalRet;
    var expRet = 2 * mult * expRetTotal;
    var calEv = cost > 0 ? (expRet / cost - 1) : 0;
    var fullHitProb = matchMeta.reduce(function(acc, mm) { return acc * mm.hit; }, 1);
    var retText = Math.abs(maxRet - minRet) < 0.05 ? ('¥' + minRet.toFixed(2)) : ('¥' + minRet.toFixed(2) + '~' + maxRet.toFixed(2));
    var evColor = calEv >= 0 ? 'var(--green)' : 'var(--red)';

    metrics.innerHTML = ''
      + '<div class="slip-metric"><div class="k">' + escHtml(curMode.label) + ' · 组合与投入</div><div class="v">' + totalCombos + '注 × ' + mult + '倍 = ¥' + cost + '</div></div>'
      + '<div class="slip-metric"><div class="k">预计奖金区间</div><div class="v">' + retText + '</div></div>'
      + '<div class="slip-metric"><div class="k">全中校准命中率</div><div class="v">' + (Math.min(0.99, fullHitProb) * 100).toFixed(1) + '%</div></div>'
      + '<div class="slip-metric"><div class="k">校准预期 EV</div><div class="v" style="color:' + evColor + '">' + (calEv >= 0 ? '+' : '') + (calEv * 100).toFixed(1) + '%</div></div>';

    slipLastSummary = summaryParts.join(' × ') + ' | ' + curMode.label + ' · ' + totalCombos + '注×' + mult + '倍=¥' + cost + ' · 奖金' + retText;
    panel.dataset.lastCost = String(cost);
    panel.dataset.lastMinRet = String(minRet);
    panel.dataset.lastPass = curMode.label;
  }

  document.querySelectorAll('.odd-cell').forEach(function(btn) {
    btn.addEventListener('click', function(e) {
      e.stopPropagation();
      if (this.disabled) return;
      var odd = parseFloat(this.getAttribute('data-odd') || '0');
      if (!odd || odd <= 1.0) return;
      var mid = this.getAttribute('data-mid') || '';
      var mkt = this.getAttribute('data-mkt') || 'had';
      var sel = this.getAttribute('data-sel') || '';
      var key = mid + '|' + mkt + '|' + sel;
      if (slipSelections[key]) {
        delete slipSelections[key];
      } else {
        slipSelections[key] = {
          key: key, mid: mid,
          jc: this.getAttribute('data-jc') || '',
          match: this.getAttribute('data-match') || '',
          mkt: mkt, mktLabel: this.getAttribute('data-mkt-label') || '',
          hcap: this.getAttribute('data-hcap') || '',
          sel: sel, selLabel: this.getAttribute('data-sel-label') || '',
          odd: odd, prob: parseFloat(this.getAttribute('data-prob') || '0'),
          isTop: this.getAttribute('data-is-top') || '0',
          single: this.getAttribute('data-single') || '0'
        };
        activeSlipTab = 'current';
        syncSlipTabButtons();
        var panel = document.getElementById('slip-panel');
        if (panel && Object.keys(slipSelections).length === 1) panel.classList.add('open');
      }
      renderSlip();
    });
  });

  function syncSlipTabButtons() {
    document.querySelectorAll('.slip-tab-btn').forEach(function(b) {
      b.classList.toggle('active', b.getAttribute('data-slip-tab') === activeSlipTab);
    });
  }
  document.querySelectorAll('.slip-tab-btn').forEach(function(b) {
    b.addEventListener('click', function() {
      activeSlipTab = this.getAttribute('data-slip-tab') || 'current';
      syncSlipTabButtons();
      renderSlip();
    });
  });

  var fab = document.getElementById('slip-fab');
  var panel = document.getElementById('slip-panel');
  var clearBtn = document.getElementById('slip-clear');
  var closeBtn = document.getElementById('slip-close');
  var multInp = document.getElementById('slip-mult');
  var copyBtn = document.getElementById('slip-copy');
  var saveBtn = document.getElementById('slip-save');
  if (fab && panel) fab.addEventListener('click', function() { panel.classList.toggle('open'); renderSlip(); });
  if (closeBtn && panel) closeBtn.addEventListener('click', function() { panel.classList.remove('open'); });
  if (clearBtn) clearBtn.addEventListener('click', function() { slipSelections = {}; renderSlip(); });
  if (multInp) multInp.addEventListener('input', renderSlip);
  if (saveBtn) {
    saveBtn.addEventListener('click', function() {
      var legs = Object.keys(slipSelections).map(function(k) { return slipSelections[k]; });
      if (!legs.length || !panel) return;
      var arr = loadSavedSlips();
      arr.unshift({
        date: window.PAGE_DATE || '',
        passLabel: panel.dataset.lastPass || '串关',
        cost: parseFloat(panel.dataset.lastCost || '0'),
        minRet: parseFloat(panel.dataset.lastMinRet || '0'),
        legs: legs
      });
      saveSlipsList(arr);
      var prev = this.textContent;
      this.textContent = '已存 ✓';
      var selfBtn = this;
      setTimeout(function() { selfBtn.textContent = prev; }, 1200);
      renderSlip();
    });
  }
  if (copyBtn) {
    copyBtn.addEventListener('click', function() {
      if (!slipLastSummary) return;
      var btnEl = this;
      var done = function() {
        var prev = btnEl.textContent;
        btnEl.textContent = '已复制 ✓';
        setTimeout(function() { btnEl.textContent = prev; }, 1400);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(slipLastSummary).then(done, done);
      else done();
    });
  }

  // ===== BRIEF SHARE CARD MODAL =====
  var briefOpenBtn = document.getElementById('brief-modal-open');
  var briefModal = document.getElementById('brief-modal');
  var briefCloseBtn = document.getElementById('brief-modal-close');
  var briefCopyBtn = document.getElementById('brief-copy-btn');
  if (briefOpenBtn && briefModal) {
    briefOpenBtn.addEventListener('click', function() { briefModal.classList.add('open'); });
    briefModal.addEventListener('click', function(e) { if (e.target === briefModal) briefModal.classList.remove('open'); });
  }
  if (briefCloseBtn && briefModal) briefCloseBtn.addEventListener('click', function() { briefModal.classList.remove('open'); });
  if (briefCopyBtn) {
    briefCopyBtn.addEventListener('click', function() {
      var pre = document.getElementById('brief-pre-text');
      if (!pre) return;
      var btn = this;
      var done = function() { var p = btn.textContent; btn.textContent = '已复制 ✓'; setTimeout(function() { btn.textContent = p; }, 1400); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(pre.textContent || '').then(done, done);
      else done();
    });
  }
  renderSlip();
})();
""".strip()

TRACK_RECORD_JS = r"""
(function() {
  var themeBtn = document.getElementById('theme-toggle');
  function applyTheme(t) {
    document.documentElement.setAttribute('data-theme', t);
    if (themeBtn) themeBtn.textContent = (t === 'dark') ? '☀ 亮色' : '☾ 暗黑';
  }
  var saved = '';
  try { saved = localStorage.getItem('fe_theme') || ''; } catch (e) {}
  if (!saved && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) saved = 'dark';
  applyTheme(saved || 'light');
  if (themeBtn) {
    themeBtn.addEventListener('click', function() {
      var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('fe_theme', next); } catch (e) {}
    });
  }
  document.querySelectorAll('.page-tab-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var id = this.getAttribute('data-panel');
      document.querySelectorAll('.page-tab-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      document.querySelectorAll('.page-tab-panel').forEach(function(p) { p.classList.remove('active'); });
      var el = document.getElementById(id);
      if (el) el.classList.add('active');
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  });
  var trSearch = document.getElementById('tr-league-search');
  if (trSearch) {
    trSearch.addEventListener('input', function() {
      var q = (this.value || '').trim().toLowerCase();
      document.querySelectorAll('#tr-betting .edge-table tr').forEach(function(tr, idx) {
        if (idx === 0 || tr.querySelector('th')) return;
        tr.style.display = (!q || (tr.textContent || '').toLowerCase().indexOf(q) !== -1) ? '' : 'none';
      });
    });
  }
})();
""".strip()


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def template_fingerprint() -> str:
    """模板与静态资产内容指纹，用于增量构建判定是否需要全量重刷历史归档页。"""
    payload = "\n".join([
        THEME_TOKENS_CSS,
        DAILY_STYLES_CSS,
        TRACK_RECORD_STYLES_CSS,
        WORKBENCH_JS,
        TRACK_RECORD_JS,
        "v2.0-workbench-pro",
    ])
    return _short_hash(payload)


def write_site_assets(web_dir: Path) -> dict[str, str]:
    """将公共样式与脚本按内容哈希写入 web/assets/，返回相对路径映射。"""
    assets_dir = web_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "daily_css": ("daily", "css", DAILY_STYLES_CSS),
        "track_css": ("track", "css", TRACK_RECORD_STYLES_CSS),
        "workbench_js": ("workbench", "js", WORKBENCH_JS),
        "track_js": ("track", "js", TRACK_RECORD_JS),
    }
    paths: dict[str, str] = {}
    keep_names: set[str] = set()
    for key, (prefix, ext, body) in specs.items():
        fname = f"{prefix}.{_short_hash(body)}.{ext}"
        keep_names.add(fname)
        target = assets_dir / fname
        if not target.exists():
            target.write_text(body, encoding="utf-8")
        paths[key] = f"assets/{fname}"

    # 清理过期的旧哈希资源文件，保持 web/assets/ 整洁
    for old in assets_dir.iterdir():
        if old.is_file() and old.name not in keep_names:
            if any(old.name.startswith(p + ".") for p in ("daily", "track", "workbench")):
                try:
                    old.unlink()
                except OSError:
                    pass
    return paths
