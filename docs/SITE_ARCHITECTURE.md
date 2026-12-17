# 站点渲染架构（2026-12 拆分后）

`engine/build_site.py` 原为 4,676 行的单文件（74 个函数）。现在它只保留**构建编排**；渲染函数按职责迁到 `engine/site/`。
拆分是**纯搬迁**：函数体逐字保留，唯一的机械改写是 `ROOT` → `_root()`（见下）。拆分前后整站 282 个文件逐字节一致（`build_site.py` 现为 565 行）。

## 模块地图

| 模块 | 职责 | 主要函数 |
|---|---|---|
| `engine/build_site.py` | 构建编排、增量构建摘要、CLI、向后兼容再导出 | `build_site`、`_site_inputs_digest`、`_can_skip_unchanged_site` |
| `engine/site/common.py` | 公共工具：JSON/账本/赛果读取、编号与键、结算索引、构建戳 | `_load_json`、`_jc_no`、`_settle_index`、`_root` |
| `engine/site/match_view.py` | 单场展示片段（输入 prediction dict，输出 HTML 片段，无副作用） | `_pred_pick`、`_handicap_probs`、`_collect_match_risks`、`_best_match_ev` |
| `engine/site/match_card.py` | 比赛卡片 + 展开抽屉三个标签页 | `_match_card`、`_tab_model`、`_tab_odds`、`_tab_distribution` |
| `engine/site/home_sections.py` | 首页分区：焦点栏、决策摘要、系统面板、出票、新闻、赛果 | `_sporttery_focus_bar`、`_battle_board`、`_results_section` |
| `engine/site/home_hero.py` | 首屏"预测质量"区与同档历史命中标签 | `render_hero`、`tier_chip` |
| `engine/site/parlay_section.py` | 串关建议 / 比分串 / 串关结算复盘 | `_parlay_section`、`_parlay_settle_section` |
| `engine/site/track_record.py` | 全量战绩页（含联赛矩阵、进化诊断、EV 报告） | `_render_track_record` |
| `engine/site/daily_page.py` | 单日页整页拼装 | `_render_html` |
| `engine/site/daily_brief.py` | 每日简报（Markdown） | `_build_daily_brief` |
| `engine/site/assets.py` / `svg_charts.py` | CSS/JS 资产（内容哈希外置）/ 内联 SVG 图表 | — |

依赖方向（无环）：`common` ← `match_view` ← `match_card` / `home_sections` / `parlay_section` / `track_record` ← `daily_page` ← `build_site`。

## 必须遵守的三条约定

1. **数据根目录一律用 `_root()`，不要在 `engine/site/*` 里写 `ROOT`。**
   多个测试通过 `monkeypatch.setattr(build_site, "ROOT", tmp_path)` 重定向数据目录；`_root()` 动态读取 `engine.build_site.ROOT`，
   所以重定向对所有模块生效。直接在子模块里定义自己的 `ROOT` 会让这些测试悄悄读到真实数据。
2. **增量构建摘要覆盖 `engine/site/*.py`。**
   `_site_inputs_digest` 会哈希 `build_site.py`、`engine/site/*.py`、`hit_layers/parlay_stats/experiments_prospective`。
   新增会产出 HTML 的模块时，请确认它在这个范围内，否则改了模板却可能被"输入未变"跳过重建。
3. **`engine.build_site._xxx` 保持可导入。** 被迁走的函数在 `build_site.py` 里显式再导出（含 `# noqa: F401`），
   现有测试和脚本不用改。

## 重构验证流程（改渲染代码前后都用）

```bash
# 1. 改动前先构建一份基线
python3 engine/build_site.py --full && cp -r web /tmp/baseline_web
# 2. 改动后重建，逐文件对比（自动归一化时间戳/构建版本号/输入摘要）
python3 engine/build_site.py --full
python3 scripts/site_regression.py /tmp/baseline_web web   # 退出码 0 = 全部一致
# 3. 跑测试
pytest tests -q
```

有意改变页面时，回归脚本会列出每个差异文件的前几行 diff，用来确认"只改了想改的地方"。

## 首页展开抽屉为什么用 `<template>`

每场比赛的展开抽屉（模型归因 / 赔率边际 / 体彩全玩法）约占该卡片 90% 的 DOM 节点，但默认不可见。
现在抽屉内容放在 `<template class="detail-tpl">` 里，首次展开才插入 DOM（`ensureDetail`）；标签切换用事件委托。
30 场的重日页 DOM 节点约 16,000 → 3,400，首页 3,500 → 900。注意：HTML 字节数没变（gzip 后首页约 41 KB），
所以主要收益是内存与布局成本，而不是网络传输。
